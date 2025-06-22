# wg_utils.py

import subprocess
import os
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtensionOID
from cryptography.hazmat.primitives import serialization, hashes
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.backends import default_backend
from datetime import datetime, timedelta
import ipaddress

WG_BIN = "wg"
CERT_FILE = "server.crt"
KEY_FILE = "server.key"

def generate_keypair():
    """
    Generates a WireGuard key pair (private and public keys).
    
    Returns:
        tuple: (private_key, public_key)
            - private_key (str): The generated private key
            - public_key (str): The corresponding public key
    
    Note:
        Uses the WireGuard CLI tool to generate cryptographically secure keys.
    """
    private = subprocess.check_output(f"{WG_BIN} genkey", shell=True).decode().strip()
    public = subprocess.check_output(f"echo {private} | {WG_BIN} pubkey", shell=True).decode().strip()
    return private, public

def generate_ssl_cert(cert_file=CERT_FILE, key_file=KEY_FILE, server_ip=None):
    """
    Generates an SSL certificate and private key for secure server-client communication.
    
    Args:
        cert_file (str, optional): Path to save the certificate. Defaults to CERT_FILE.
        key_file (str, optional): Path to save the private key. Defaults to KEY_FILE.
        server_ip (str, optional): IP address of the server. If provided, adds it to SAN.
    
    Returns:
        tuple: (cert_file, key_file)
            - cert_file (str): Path to the generated certificate
            - key_file (str): Path to the generated private key
    
    Note:
        - Generates a 4096-bit RSA key pair
        - Certificate valid for 1 year
        - Includes Subject Alternative Names for localhost and server IP
        - Uses SHA-256 for signing
        - Includes Key Usage and Extended Key Usage extensions
    """
    if os.path.exists(cert_file) and os.path.exists(key_file):
        return cert_file, key_file

    # Generate a stronger private key (4096 bits for better security)
    key = rsa.generate_private_key(
        public_exponent=65537, 
        key_size=4096,  # Increased from 2048
        backend=default_backend()
    )
    
    # Create certificate subject and issuer
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, u"IS"),
        x509.NameAttribute(NameOID.STATE_OR_PROVINCE_NAME, u"HRZ"),
        x509.NameAttribute(NameOID.LOCALITY_NAME, u"Herzliya"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, u"SigmaVPN"),
        x509.NameAttribute(NameOID.ORGANIZATIONAL_UNIT_NAME, u"VPN Services"),
        x509.NameAttribute(NameOID.COMMON_NAME, u"SigmaVPN Server"),
    ])
    
    # Create certificate builder
    cert_builder = x509.CertificateBuilder()
    cert_builder = cert_builder.subject_name(subject)
    cert_builder = cert_builder.issuer_name(issuer)
    cert_builder = cert_builder.public_key(key.public_key())
    cert_builder = cert_builder.serial_number(x509.random_serial_number())
    cert_builder = cert_builder.not_valid_before(datetime.utcnow())
    cert_builder = cert_builder.not_valid_after(datetime.utcnow() + timedelta(days=365))
    
    # Add Subject Alternative Names for better security
    san_list = [x509.DNSName(u"localhost")]
    if server_ip:
        try:
            san_list.append(x509.IPAddress(ipaddress.ip_address(server_ip)))
        except ValueError:
            # If not a valid IP, treat as DNS name
            san_list.append(x509.DNSName(server_ip))
    
    # Add common localhost IPs
    san_list.extend([
        x509.IPAddress(ipaddress.ip_address(u"127.0.0.1")),
        x509.IPAddress(ipaddress.ip_address(u"::1")),
    ])
    
    cert_builder = cert_builder.add_extension(
        x509.SubjectAlternativeName(san_list),
        critical=False,
    )
    
    # Add Key Usage extension
    cert_builder = cert_builder.add_extension(
        x509.KeyUsage(
            digital_signature=True,
            key_encipherment=True,
            key_agreement=False,
            key_cert_sign=False,
            crl_sign=False,
            content_commitment=False,
            data_encipherment=False,
            encipher_only=False,
            decipher_only=False,
        ),
        critical=True,
    )
    
    # Add Extended Key Usage for server authentication
    cert_builder = cert_builder.add_extension(
        x509.ExtendedKeyUsage([
            x509.oid.ExtendedKeyUsageOID.SERVER_AUTH,
            x509.oid.ExtendedKeyUsageOID.CLIENT_AUTH,
        ]),
        critical=True,
    )
    
    # Sign the certificate with SHA-256 (more secure than SHA-1)
    cert = cert_builder.sign(key, hashes.SHA256(), default_backend())

    # Write certificate to file
    with open(cert_file, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    
    # Write private key to file with better encryption
    with open(key_file, "wb") as f:
        f.write(key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,  # More secure format
            encryption_algorithm=serialization.NoEncryption(),  # For dev only
        ))

    print(f"[+] Generated SSL certificate: {cert_file}")
    print(f"[+] Generated SSL private key: {key_file}")
    return cert_file, key_file
