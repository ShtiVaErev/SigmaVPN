import socket
import json
import subprocess
import os
import threading
import time
import ssl
import shutil
from elevate import elevate
from wg_utils import generate_keypair

SERVER_PORT = 5000
FILE_TRANSFER_PORT = 5001

WIREGUARD_EXE = r"C:\Program Files\WireGuard\wireguard.exe"
CONFIG_PATH = os.path.abspath("client.conf")
RECEIVED_FILES_DIR = os.path.abspath("received_files")

SUBNET_BASE = "10.8.0."
CLIENT_ID = os.getpid() % 100 + 10  # unique-ish IP offset
MY_IP = SUBNET_BASE + str(CLIENT_ID)

# Create received files directory if it doesn't exist
os.makedirs(RECEIVED_FILES_DIR, exist_ok=True)

def add_peer_to_running_interface(public_key, ip, endpoint):
    """
    Adds a new peer to the running WireGuard interface.
    
    Args:
        public_key (str): Peer's WireGuard public key
        ip (str): Peer's assigned IP address
        endpoint (str): Peer's endpoint (IP:port)
    
    Note:
        Configures peer with:
        - Allowed IPs (single IP with /32 mask)
        - Endpoint for connection
        - Persistent keepalive (25 seconds)
    """
    try:
        subprocess.run([
            "wg", "set", "client",
            "peer", public_key,
            "allowed-ips", f"{ip}/32",
            "endpoint", endpoint,
            "persistent-keepalive", "25"
        ], check=True)
        print(f"[+] Added peer {public_key[:8]}... with IP {ip}")
    except subprocess.CalledProcessError as e:
        print(f"[-] Failed to add peer: {e}")

def remove_peer_from_interface(public_key):
    """
    Removes a peer from the WireGuard interface.
    
    Args:
        public_key (str): Public key of the peer to remove
    
    Note:
        Removes all configuration for the specified peer
        including routing rules and connection settings
    """
    try:
        subprocess.run(["wg", "set", "client", "peer", public_key, "remove"], check=True)
        print(f"[+] Removed peer {public_key[:8]}...")
    except subprocess.CalledProcessError as e:
        print(f"[-] Failed to remove peer: {e}")

def handle_file_transfer(sock, callback=None):
    """
    Handles an incoming file transfer from a peer.
    
    Args:
        sock (socket.socket): Socket connection with the peer
        callback (callable, optional): Function to call after successful transfer
            Called with (sender_name, file_path)
    
    Returns:
        str or None: Path to the received file if successful, None if failed
    
    Process:
        1. Receives file metadata (name, size, sender)
        2. Creates unique filename with timestamp
        3. Sends acknowledgment
        4. Receives file data in chunks
        5. Saves file and calls callback
    
    Note:
        Uses 8KB chunks for file transfer
        Handles connection errors gracefully
    """
    try:
        # Receive file info
        file_info_data = sock.recv(1024)
        if not file_info_data:
            return None
            
        file_info = json.loads(file_info_data.decode())
        file_name = file_info['file_name']
        file_size = file_info['file_size']
        sender_name = file_info.get('sender_name', 'Unknown')
        
        print(f"[+] Receiving file '{file_name}' ({file_size} bytes) from {sender_name}")
        
        # Create destination path with timestamp to avoid conflicts
        timestamp = int(time.time())
        base_name, ext = os.path.splitext(file_name)
        dest_filename = f"{base_name}_{timestamp}{ext}"
        dest_path = os.path.join(RECEIVED_FILES_DIR, dest_filename)
        
        # Send acknowledgment
        sock.send(b"OK")
        
        # Receive file data
        with open(dest_path, 'wb') as f:
            remaining = file_size
            while remaining > 0:
                chunk_size = min(remaining, 8192)
                chunk = sock.recv(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        
        print(f"[+] File received and saved to: {dest_path}")
        
        # Call callback if provided (for UI notification)
        if callback:
            callback(sender_name, dest_path)
        
        return dest_path
    except Exception as e:
        print(f"[-] File transfer error: {e}")
        return None

def start_file_transfer_listener(callback=None):
    """
    Starts a file transfer listener in a separate thread.
    
    Args:
        callback (callable, optional): Function to call after successful transfer
            Called with (sender_name, file_path)
    
    Process:
        1. Creates TCP listener on FILE_TRANSFER_PORT
        2. Accepts incoming connections
        3. Handles each transfer in a separate thread
        4. Automatically restarts on errors
    
    Note:
        Runs as a daemon thread
        Implements 30-second timeout for accept
        Handles connection errors gracefully
    """
    def listener_thread():
        listener_socket = None
        while True:
            try:
                # Create a socket to listen for incoming connections
                listener_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                listener_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                
                # Bind to all interfaces on the file transfer port
                listener_socket.bind((MY_IP, FILE_TRANSFER_PORT))
                listener_socket.listen(1)
                listener_socket.settimeout(30)  # 30 second timeout for accept
                
                print(f"[+] File transfer listener started on {MY_IP}:{FILE_TRANSFER_PORT}")
                
                while True:
                    try:
                        # Accept connection
                        conn, addr = listener_socket.accept()
                        print(f"[+] File transfer connection from {addr[0]}:{addr[1]}")
                        
                        # Handle the file transfer in a separate thread to avoid blocking
                        def handle_transfer():
                            try:
                                dest_path = handle_file_transfer(conn, callback)
                                if dest_path:
                                    print(f"[+] File transfer completed: {dest_path}")
                                else:
                                    print(f"[-] File transfer failed")
                            except Exception as e:
                                print(f"[-] File transfer handling error: {e}")
                            finally:
                                try:
                                    conn.close()
                                except:
                                    pass
                        
                        threading.Thread(target=handle_transfer, daemon=True).start()
                        
                    except socket.timeout:
                        # Timeout is normal, continue listening
                        continue
                    except Exception as e:
                        print(f"[-] Error accepting file transfer connection: {e}")
                        break
                        
            except Exception as e:
                print(f"[-] File transfer listener error: {e}")
                if listener_socket:
                    try:
                        listener_socket.close()
                    except:
                        pass
                    listener_socket = None
            
            # Wait before retrying
            time.sleep(5)
    
    threading.Thread(target=listener_thread, daemon=True).start()

def send_file_to_peer(peer_ip, file_path, sender_name="Unknown"):
    """
    Sends a file to a peer.
    
    Args:
        peer_ip (str): IP address of the peer
        file_path (str): Path to the file to send
        sender_name (str, optional): Name of the sender. Defaults to "Unknown"
    
    Returns:
        bool: True if transfer successful, False otherwise
    
    Process:
        1. Establishes TCP connection with retries
        2. Sends file metadata
        3. Waits for acknowledgment
        4. Sends file data in chunks
        5. Shows progress during transfer
    
    Note:
        Uses 8KB chunks for transfer
        Implements 3 retry attempts
        60-second connection timeout
    """
    try:
        print(f"[+] Attempting to send file {file_path} to {peer_ip}")
        
        # Create a socket to send the file with longer timeout
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(60)  # Increased timeout to 60 seconds
        
        # Add connection retry logic
        max_retries = 3
        for attempt in range(max_retries):
            try:
                print(f"[+] Connection attempt {attempt + 1} to {peer_ip}:{FILE_TRANSFER_PORT}")
                sock.connect((peer_ip, FILE_TRANSFER_PORT))
                print(f"[+] Connected to {peer_ip}")
                break
            except socket.timeout:
                print(f"[-] Connection timeout to {peer_ip} (attempt {attempt + 1})")
                if attempt == max_retries - 1:
                    raise Exception(f"Failed to connect to {peer_ip} after {max_retries} attempts")
            except Exception as e:
                print(f"[-] Connection error to {peer_ip}: {e} (attempt {attempt + 1})")
                if attempt == max_retries - 1:
                    raise
            time.sleep(2)  # Wait before retry
        
        # Send file info
        file_name = os.path.basename(file_path)
        file_size = os.path.getsize(file_path)
        file_info = {
            'file_name': file_name,
            'file_size': file_size,
            'sender_name': sender_name
        }
        
        file_info_json = json.dumps(file_info).encode()
        sock.send(file_info_json)
        print(f"[+] Sent file info: {file_info}")
        
        # Wait for acknowledgment
        ack = sock.recv(2)
        if ack != b"OK":
            raise Exception("Peer did not acknowledge file transfer")
        print(f"[+] Received acknowledgment from peer")
        
        # Send file data
        with open(file_path, 'rb') as f:
            sent = 0
            total_size = file_size
            while sent < total_size:
                chunk = f.read(8192)
                if not chunk:
                    break
                
                bytes_sent = sock.send(chunk)
                sent += bytes_sent
                
                # Progress indicator
                progress = (sent / total_size) * 100
                if sent % (8192 * 10) == 0 or sent == total_size:  # Every 80KB or at end
                    print(f"[+] Progress: {progress:.1f}% ({sent}/{total_size} bytes)")
        
        sock.close()
        print(f"[+] File sent successfully to {peer_ip}")
        return True
        
    except Exception as e:
        print(f"[-] File send error to {peer_ip}: {e}")
        try:
            sock.close()
        except:
            pass
        return False

def listen_for_updates(sock, on_new_peer=None, on_peer_disconnected=None):
    """
    Listens for peer updates from the server.
    
    Args:
        sock (ssl.SSLSocket): SSL-wrapped socket connection to server
        on_new_peer (callable, optional): Function to call when new peer connects
            Called with peer dict containing public_key, ip, endpoint
        on_peer_disconnected (callable, optional): Function to call when peer disconnects
            Called with peer's public key
    
    Process:
        1. Listens for server messages
        2. Handles new peer notifications
        3. Handles peer disconnection notifications
        4. Updates WireGuard interface accordingly
    
    Note:
        Runs in a loop until connection is closed
        Handles JSON parsing errors gracefully
    """
    while True:
        try:
            data = json.loads(sock.recv(2048).decode())
            if "new_peer" in data:
                peer = data["new_peer"]
                print(f"[+] New peer connected: {peer}")
                add_peer_to_running_interface(peer["public_key"], peer["ip"], peer["endpoint"])
                if on_new_peer:
                    on_new_peer(peer)
            elif "peer_disconnected" in data:
                peer_key = data["peer_disconnected"]
                print(f"[-] Peer disconnected: {peer_key}")
                # Remove peer from WireGuard interface
                remove_peer_from_interface(peer_key)
                if on_peer_disconnected:
                    on_peer_disconnected(peer_key)
        except Exception as e:
            print(f"[-] Update listener error: {e}")
            break

def write_config(private_key, my_ip, peers):
    """
    Writes WireGuard configuration file.
    
    Args:
        private_key (str): Client's private key
        my_ip (str): Client's assigned IP
        peers (list): List of peer dictionaries with public_key, ip, endpoint
    
    Returns:
        str: Generated configuration
    
    Note:
        Creates standard WireGuard config format
        Includes interface and peer sections
        Sets up routing and keepalive
    """
    config = f"""[Interface]
PrivateKey = {private_key}
Address = {my_ip}/24
DNS = 1.1.1.1

"""
    for peer in peers:
        config += f"""[Peer]
PublicKey = {peer['public_key']}
AllowedIPs = {peer['ip']}/32
Endpoint = {peer['endpoint']}
PersistentKeepalive = 25

"""
    return config

def apply_config_windows(path):
    """
    Applies WireGuard configuration on Windows.
    
    Args:
        path (str): Path to the configuration file
    
    Process:
        1. Uninstalls existing tunnel service
        2. Installs new tunnel service
        3. Waits for interface to come up
    
    Note:
        Requires administrative privileges
        Uses WireGuard Windows service
    """
    try:
        # Uninstall existing tunnel service if it exists
        subprocess.run([WIREGUARD_EXE, '/uninstalltunnelservice', 'client'], 
                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Install new tunnel service
        subprocess.run([WIREGUARD_EXE, '/installtunnelservice', path], check=True)
        print(f"[+] WireGuard tunnel service installed successfully")
    except subprocess.CalledProcessError as e:
        print(f"[-] Failed to apply WireGuard config: {e}")
        raise

def uninstall_tunnel_service():
    """
    Uninstalls the WireGuard tunnel service.
    
    Note:
        Removes the tunnel service
        Cleans up interface configuration
        Requires administrative privileges
    """
    try:
        subprocess.run([WIREGUARD_EXE, '/uninstalltunnelservice', 'client'], check=True)
        print(f"[+] WireGuard tunnel service uninstalled successfully")
    except subprocess.CalledProcessError as e:
        print(f"[-] Failed to uninstall tunnel service: {e}")

def get_listen_port():
    """
    Gets the current WireGuard listen port.
    
    Returns:
        int: The listen port number
    
    Note:
        Falls back to default port 51820 if unable to determine
    """
    try:
        result = subprocess.check_output(["wg", "show", "client", "listen-port"], text=True)
        return int(result.strip())
    except Exception as e:
        print("[-] Could not determine listen port:", e)
        return 51820  # fallback

def setup_firewall_rules():
    """
    Sets up Windows firewall rules for the VPN.
    
    Process:
        1. Adds inbound rule for WireGuard
        2. Adds outbound rule for WireGuard
        3. Adds rules for file transfer port
    
    Note:
        Requires administrative privileges
        Uses Windows Firewall API
    """
    try:
        # Add inbound rule for WireGuard
        subprocess.run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            "name=WireGuard VPN",
            "dir=in",
            "action=allow",
            "protocol=UDP",
            "localport=51820"
        ], check=True)
        
        # Add outbound rule for WireGuard
        subprocess.run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            "name=WireGuard VPN",
            "dir=out",
            "action=allow",
            "protocol=UDP",
            "localport=51820"
        ], check=True)
        
        # Add rules for file transfer port
        subprocess.run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            "name=VPN File Transfer",
            "dir=in",
            "action=allow",
            "protocol=TCP",
            "localport=5001"
        ], check=True)
        
        subprocess.run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            "name=VPN File Transfer",
            "dir=out",
            "action=allow",
            "protocol=TCP",
            "localport=5001"
        ], check=True)
        
        print("[+] Firewall rules added successfully")
    except subprocess.CalledProcessError as e:
        print(f"[-] Failed to add firewall rules: {e}")

def connect_to_server(server_ip, on_new_peer=None, on_peer_disconnected=None, file_received_callback=None):
    """
    Connects to the VPN server and sets up the client.
    
    Args:
        server_ip (str): IP address of the server
        on_new_peer (callable, optional): Function to call when new peer connects
        on_peer_disconnected (callable, optional): Function to call when peer disconnects
        file_received_callback (callable, optional): Function to call when file is received
    
    Returns:
        tuple: (my_ip, peer_list, private_key, public_key, ssl_sock)
            - my_ip (str): Assigned IP address
            - peer_list (list): List of connected peers
            - private_key (str): Generated private key
            - public_key (str): Generated public key
            - ssl_sock (ssl.SSLSocket): SSL connection to server
    
    Process:
        1. Generates key pair
        2. Connects to server with SSL
        3. Sets up WireGuard interface
        4. Starts file transfer listener
        5. Starts update listener
    
    Note:
        Requires administrative privileges
        Sets up firewall rules
        Handles connection errors
    """
    try:
        # Generate key pair
        private_key, public_key = generate_keypair()
        
        # Connect to server with SSL
        context = ssl.create_default_context()
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        
        sock = socket.socket()
        ssl_sock = context.wrap_socket(sock, server_hostname=server_ip)
        ssl_sock.connect((server_ip, SERVER_PORT))
        
        # Send client info
        client_info = {
            "public_key": public_key,
            "ip": MY_IP,
            "listen_port": get_listen_port()
        }
        ssl_sock.send(json.dumps(client_info).encode())
        
        # Receive peer list
        data = json.loads(ssl_sock.recv(2048).decode())
        peer_list = data.get("full_peers", [])
        
        # Write and apply WireGuard config
        config = write_config(private_key, MY_IP, peer_list)
        with open(CONFIG_PATH, "w") as f:
            f.write(config)
        
        apply_config_windows(CONFIG_PATH)
        setup_firewall_rules()
        
        # Start file transfer listener
        start_file_transfer_listener(file_received_callback)
        
        # Start update listener in a separate thread
        threading.Thread(
            target=listen_for_updates,
            args=(ssl_sock, on_new_peer, on_peer_disconnected),
            daemon=True
        ).start()
        
        return MY_IP, peer_list, private_key, public_key, ssl_sock
        
    except Exception as e:
        print(f"[-] Connection error: {e}")
        raise

def disconnect_from_server(ssl_sock):
    """
    Disconnects from the VPN server and cleans up.
    
    Args:
        ssl_sock (ssl.SSLSocket): SSL connection to server
    
    Process:
        1. Closes SSL connection
        2. Uninstalls tunnel service
        3. Cleans up configuration
    
    Note:
        Handles cleanup errors gracefully
    """
    try:
        ssl_sock.close()
    except:
        pass
    
    try:
        uninstall_tunnel_service()
    except:
        pass
    
    try:
        os.remove(CONFIG_PATH)
    except:
        pass

def main():
    """
    Main function to run the VPN client.
    
    Process:
        1. Elevates privileges
        2. Connects to server
        3. Maintains connection
        4. Handles cleanup on exit
    
    Note:
        Requires administrative privileges
        Handles keyboard interrupt for clean exit
    """
    try:
        elevate()
        
        server_ip = input("Enter server IP: ")
        my_ip, peer_list, private_key, public_key, ssl_sock = connect_to_server(server_ip)
        
        print(f"[+] Connected to server. Assigned IP: {my_ip}")
        print(f"[+] Connected peers: {len(peer_list)}")
        
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            print("\n[+] Shutting down...")
        finally:
            disconnect_from_server(ssl_sock)
            
    except Exception as e:
        print(f"[-] Error: {e}")
        return 1
    
    return 0

if __name__ == "__main__":
    exit(main())
