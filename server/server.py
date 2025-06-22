import socket
import threading
import json
import sqlite3
import time
import ssl
from wg_utils import generate_keypair, generate_ssl_cert


HOST = '0.0.0.0'
PORT = 5000

DB_PATH = "clients.db"
client_sockets = []
lock = threading.Lock()

def init_db():
    """
    Initializes the SQLite database for storing client information.
    
    Creates a new 'clients' table with the following schema:
    - public_key (TEXT): Primary key, stores client's WireGuard public key
    - ip (TEXT): Client's assigned IP address
    - endpoint (TEXT): Client's endpoint (IP:port)
    - last_seen (REAL): Timestamp of last client activity
    - connected (INTEGER): Connection status (1=connected, 0=disconnected)
    
    Note: Drops existing table if it exists to ensure clean state.
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('DROP TABLE IF EXISTS clients')
    c.execute('''CREATE TABLE clients (
        public_key TEXT PRIMARY KEY,
        ip TEXT,
        endpoint TEXT,
        last_seen REAL,
        connected INTEGER DEFAULT 1
    )''')
    conn.commit()
    conn.close()

def add_or_update_client(pubkey, ip, endpoint):
    """
    Adds or updates a client's information in the database.
    
    Args:
        pubkey (str): Client's WireGuard public key
        ip (str): Client's assigned IP address
        endpoint (str): Client's endpoint (IP:port)
    
    Note:
        Uses REPLACE INTO to handle both new clients and updates
        Sets connected status to 1 and updates last_seen timestamp
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('REPLACE INTO clients (public_key, ip, endpoint, last_seen, connected) VALUES (?, ?, ?, ?, 1)', 
              (pubkey, ip, endpoint, time.time()))
    conn.commit()
    conn.close()

def mark_client_disconnected(pubkey):
    """
    Marks a client as disconnected in the database.
    
    Args:
        pubkey (str): Public key of the disconnected client
    
    Note:
        Only updates the connected status to 0
        Does not remove the client's record
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('UPDATE clients SET connected = 0 WHERE public_key = ?', (pubkey,))
    conn.commit()
    conn.close()

def get_all_clients():
    """
    Retrieves information about all currently connected clients.
    
    Returns:
        list: List of dictionaries containing client information
            Each dict has keys: public_key, ip, endpoint
    
    Note:
        Only returns clients with connected=1
    """
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    c.execute('SELECT public_key, ip, endpoint FROM clients WHERE connected = 1')
    rows = c.fetchall()
    conn.close()
    return [{"public_key": pub, "ip": ip, "endpoint": endpoint} for pub, ip, endpoint in rows]

def remove_dead_connections():
    """
    Removes connections that are no longer active.
    
    Process:
    1. Sends ping to each client
    2. Removes clients that don't respond
    3. Marks removed clients as disconnected in database
    
    Note:
        Uses thread-safe operations with lock
        Prints status messages for removed connections
    """
    disconnected = []
    with lock:
        for sock, pk in client_sockets[:]:
            try:
                # Try to send a small ping to check if connection is alive
                sock.send(json.dumps({"ping": True}).encode())
            except:
                disconnected.append((sock, pk))
                
        # Remove dead connections
        for dead_sock, dead_pk in disconnected:
            if (dead_sock, dead_pk) in client_sockets:
                client_sockets.remove((dead_sock, dead_pk))
                mark_client_disconnected(dead_pk)
                print(f"[-] Removed dead connection for {dead_pk[:8]}...")

def notify_clients_of_disconnect(disconnected_key):
    """
    Notifies all other clients that a peer has disconnected.
    
    Args:
        disconnected_key (str): Public key of the disconnected client
    
    Process:
    1. Creates disconnect notification message
    2. Sends to all connected clients except the disconnected one
    3. Removes any clients that fail to receive the notification
    
    Note:
        Uses thread-safe operations with lock
        Prints status messages for notifications
    """
    disconnect_info = {"peer_disconnected": disconnected_key}
    disconnected = []
    
    with lock:
        for sock, pk in client_sockets[:]:
            if pk == disconnected_key:
                continue
            try:
                sock.send(json.dumps(disconnect_info).encode())
                print(f"[+] Notified {pk[:8]}... of peer disconnect")
            except:
                disconnected.append((sock, pk))
        
        # Remove any connections that failed during notification
        for dead in disconnected:
            if dead in client_sockets:
                client_sockets.remove(dead)

def client_handler(conn, addr):
    """
    Handles individual client connections and communication.
    
    Args:
        conn (ssl.SSLSocket): SSL-wrapped socket connection
        addr (tuple): Client's address (IP, port)
    
    Process:
    1. Sends current peer list to new client
    2. Receives client information
    3. Updates database with client info
    4. Notifies other clients of new peer
    5. Maintains connection for updates and pings
    6. Handles client disconnection
    
    Note:
        Runs in a separate thread for each client
        Implements ping/pong for connection monitoring
        Handles various error conditions gracefully
    """
    print(f"[+] Connection from {addr}")
    public_key = None
    
    try:
        # First, send the full peer list to the new client
        peer_list = [p for p in get_all_clients()]
        conn.send(json.dumps({"full_peers": peer_list}).encode())

        # Now receive the client's info (public_key, ip, listen_port)
        data = json.loads(conn.recv(1024).decode())
        public_key = data["public_key"]
        ip = data["ip"]
        listen_port = data.get("listen_port", 51820)  # Default to 51820 if not provided
        endpoint = f"{addr[0]}:{listen_port}"
        
        print(f"[+] Client registered: {public_key[:8]}... at {ip} (endpoint: {endpoint})")
    except Exception as e:
        print("[-] Invalid client data:", e)
        conn.close()
        return

    add_or_update_client(public_key, ip, endpoint)

    # Track this client connection
    with lock:
        client_sockets.append((conn, public_key))

    # Notify other clients of the new peer
    new_peer_info = {"new_peer": {"public_key": public_key, "ip": ip, "endpoint": endpoint}}
    disconnected = []
    with lock:
        for sock, pk in client_sockets:
            if pk == public_key:
                continue
            try:
                sock.send(json.dumps(new_peer_info).encode())
                print(f"[+] Notified {pk[:8]}... of new peer")
            except:
                disconnected.append((sock, pk))

        # Remove any dead connections
        for dead in disconnected:
            if dead in client_sockets:
                client_sockets.remove(dead)

    # Keep the socket open for further updates and handle pings
    try:
        while True:
            try:
                # Set a timeout to periodically check connection
                conn.settimeout(30)
                data = conn.recv(1024)
                if not data:
                    break
                
                # Handle incoming messages (like ping responses)
                try:
                    msg = json.loads(data.decode())
                    if "ping" in msg:
                        # Respond to ping
                        conn.send(json.dumps({"pong": True}).encode())
                except:
                    # Ignore non-JSON messages
                    pass
                    
            except socket.timeout:
                # Send periodic ping to check if client is alive
                try:
                    conn.send(json.dumps({"ping": True}).encode())
                except:
                    break
            except:
                break
    except:
        pass
    finally:
        print(f"[-] Client {public_key[:8] if public_key else 'unknown'}... disconnected")
        
        # Mark client as disconnected in database
        if public_key:
            mark_client_disconnected(public_key)
            
            # Remove this client's connection
            with lock:
                client_sockets[:] = [(s, k) for s, k in client_sockets if s != conn]
            
            # Notify other clients that this peer disconnected
            notify_clients_of_disconnect(public_key)
        
        try:
            conn.close()
        except:
            pass

def cleanup_thread():
    """
    Periodically cleans up dead connections and maintains server health.
    
    Process:
    1. Runs every 30 seconds
    2. Removes dead connections
    3. Updates database state
    
    Note:
        Runs as a daemon thread
        Continues until server shutdown
        Uses thread-safe operations
    """
    while True:
        time.sleep(30)
        remove_dead_connections()

def main():
    """
    Main function to run the VPN server.
    
    Process:
    1. Initializes database
    2. Generates SSL certificates
    3. Sets up SSL context
    4. Starts cleanup thread
    5. Listens for client connections
    6. Handles each client in a separate thread
    
    Note:
        Uses TLS 1.2+ for security
        Handles multiple clients concurrently
        Implements graceful shutdown
    """
    # Initialize database
    init_db()
    
    # Generate SSL certificate if needed
    cert_file, key_file = generate_ssl_cert()
    
    # Set up SSL context
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert_file, key_file)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    
    # Create server socket
    server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server_socket.bind((HOST, PORT))
    server_socket.listen(5)
    
    print(f"[+] Server listening on {HOST}:{PORT}")
    
    # Start cleanup thread
    threading.Thread(target=cleanup_thread, daemon=True).start()
    
    try:
        while True:
            # Accept new connections
            client_socket, addr = server_socket.accept()
            
            # Wrap socket with SSL
            ssl_socket = context.wrap_socket(client_socket, server_side=True)
            
            # Handle client in a separate thread
            threading.Thread(target=client_handler, args=(ssl_socket, addr), daemon=True).start()
            
    except KeyboardInterrupt:
        print("\n[+] Shutting down server...")
    finally:
        server_socket.close()

if __name__ == "__main__":
    main()
