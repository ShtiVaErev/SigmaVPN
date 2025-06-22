import sys
import os
import json
import socket
import threading
import time
import subprocess
from datetime import datetime
from PyQt5.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                            QHBoxLayout, QLabel, QPushButton, QLineEdit, 
                            QTabWidget, QFrame, QGridLayout, QStackedWidget,
                            QDialog, QMessageBox, QListWidget, QListWidgetItem,
                            QMenu, QAction, QSplitter, QScrollArea, QFileDialog)
from PyQt5.QtGui import QIcon, QPixmap, QFont, QColor
from PyQt5.QtCore import Qt, QSize, pyqtSignal, QThread, QTimer, QEvent, QObject, QMetaObject, Q_ARG, pyqtSlot
from PyQt5.QtCore import QUrl
from PyQt5.QtWidgets import QDesktopWidget
from client import connect_to_server, handle_file_transfer, WIREGUARD_EXE
from elevate import elevate

# Mock data for demonstration
MOCK_DEVICES = [
]

MOCK_SYSTEM_INFO = {
    "os": "Windows 10 Pro",
    "cpu": "Intel Core i7-10700K",
    "memory": "16 GB",
    "disk": "512 GB SSD",
    "uptime": "3 days, 5 hours",
    "networkUsage": {
        "sent": "1.2 GB",
        "received": "3.5 GB",
    }
}

class SocketClient(QObject):
    """Socket client to communicate with the VPN server"""
    
    peer_added = pyqtSignal(dict)
    peer_disconnected = pyqtSignal(str)
    file_received = pyqtSignal(str, str)  # sender_name, file_path
    
    def __init__(self):
        super().__init__()
        self.server_ip = ""
        self.connected = False
        self.my_ip = None
        self.peer_list = []
        self.private_key = None
        self.public_key = None
        self.ssl_sock = None
    
    def _on_new_peer(self, peer):
        # Add to peer_list if not already present
        if not any(p.get("public_key") == peer.get("public_key") for p in self.peer_list):
            self.peer_list.append(peer)
            self.peer_added.emit(peer)
    
    def _on_peer_disconnected(self, peer_key):
        # Remove from peer_list
        self.peer_list = [p for p in self.peer_list if p.get("public_key") != peer_key]
        self.peer_disconnected.emit(peer_key)
    
    def _on_file_received(self, sender_name, file_path):
        # Emit signal for UI to handle
        self.file_received.emit(sender_name, file_path)
    
    def connect(self, server_ip):
        try:
            # Import here to avoid circular imports            
            my_ip, peer_list, private, public, ssl_sock = connect_to_server(
                server_ip, 
                on_new_peer=self._on_new_peer, 
                on_peer_disconnected=self._on_peer_disconnected,
                file_received_callback=self._on_file_received
            )
            self.server_ip = server_ip
            self.connected = True
            self.my_ip = my_ip
            self.peer_list = peer_list
            self.private_key = private
            self.public_key = public
            self.ssl_sock = ssl_sock
            return my_ip
        except Exception as e:
            print(f"Connection error: {e}")
            raise
    
    def disconnect(self):
        if self.connected:
            try:
                # Import here to avoid circular imports
                from client import disconnect_from_server
                disconnect_from_server(self.ssl_sock)
            except Exception as e:
                print(f"Disconnect error: {e}")
            finally:
                self.connected = False
                self.my_ip = None
                self.peer_list = []
                self.private_key = None
                self.public_key = None
                self.ssl_sock = None
    
    def send_file_to_peer(self, peer_ip, file_path):
        try:
            # Import here to avoid circular imports
            from client import send_file_to_peer
            return send_file_to_peer(peer_ip, file_path, "This Device")
        except Exception as e:
            print(f"File send error: {e}")
            return False
    
    def get_connected_devices(self):
        # Format the peer list for the UI
        devices = []
        # Add this device first
        devices.append({
            "id": "0",
            "name": "This Device",
            "ip": self.my_ip,
            "status": "online",
            "type": "laptop",
            "lastSeen": "now",
            "public_key": self.public_key,
        })
        # Add peers
        for idx, peer in enumerate(self.peer_list, start=1):
            devices.append({
                "id": str(idx),
                "name": f"Device {idx}",
                "ip": peer.get("ip", "unknown"),
                "status": "online",
                "type": "laptop",
                "lastSeen": "now",
                "public_key": peer.get("public_key"),
            })
        return devices
    
    def disconnect_device(self, device_id):
        # Not implemented in real client - devices disconnect themselves
        return False

class ConnectionWorker(QThread):
    """Worker thread for connecting to the server"""
    
    finished = pyqtSignal(str)
    error = pyqtSignal(str)
    
    def __init__(self, socket_client, server_ip):
        super().__init__()
        self.socket_client = socket_client
        self.server_ip = server_ip
        
    def run(self):
        try:
            assigned_ip = self.socket_client.connect(self.server_ip)
            self.finished.emit(assigned_ip)
        except Exception as e:
            self.error.emit(str(e))

class DeviceListWorker(QThread):
    """Worker thread for fetching device list"""
    
    finished = pyqtSignal(list)
    
    def __init__(self, socket_client):
        super().__init__()
        self.socket_client = socket_client
        
    def run(self):
        devices = self.socket_client.get_connected_devices()
        self.finished.emit(devices)

class ConnectionScreen(QWidget):
    """Connection screen widget"""
    
    connected = pyqtSignal(str, str)  # server_ip, assigned_ip
    
    def __init__(self, socket_client):
        super().__init__()
        self.socket_client = socket_client
        self.init_ui()
        
    def init_ui(self):
        # Main layout
        layout = QVBoxLayout()
        layout.setContentsMargins(50, 50, 50, 50)
        
        # Card frame
        card = QFrame()
        card.setObjectName("connectionCard")
        card.setStyleSheet("""
            #connectionCard {
                background-color: white;
                border-radius: 8px;
                border: 1px solid #e2e8f0;
            }
        """)
        card_layout = QVBoxLayout()
        
        # Header
        header_layout = QVBoxLayout()
        
        # Logo
        logo_label = QLabel()
        logo_label.setAlignment(Qt.AlignCenter)
        logo_path = os.path.join(os.path.dirname(__file__), "logo.jpg")
        pixmap = QPixmap(logo_path)
        scaled_pixmap = pixmap.scaled(120, 120, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        logo_label.setPixmap(scaled_pixmap)
        header_layout.addWidget(logo_label)
        
        # Title
        title = QLabel("SigmaVPN Network Project")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size: 28px; font-weight: bold; margin-top: 10px; color: #2563eb;")
        header_layout.addWidget(title)
        
        # Description
        description = QLabel("Enter the server IP address to establish a secure connection")
        description.setAlignment(Qt.AlignCenter)
        description.setStyleSheet("color: #64748b; margin-bottom: 20px; font-size: 16px;")
        header_layout.addWidget(description)
        
        card_layout.addLayout(header_layout)
        
        # Server IP input
        input_layout = QHBoxLayout()
        
        server_label = QLabel("🖥️")  # Server icon
        server_label.setStyleSheet("font-size: 20px; padding: 5px;")
        input_layout.addWidget(server_label)
        
        self.server_ip_input = QLineEdit()
        self.server_ip_input.setPlaceholderText("Server IP (e.g., 192.168.1.100)")
        self.server_ip_input.setStyleSheet("""
            QLineEdit {
                padding: 12px;
                border: 2px solid #e2e8f0;
                border-radius: 8px;
                font-size: 16px;
                background-color: white;
            }
            QLineEdit:focus {
                border-color: #2563eb;
                outline: none;
            }
        """)
        input_layout.addWidget(self.server_ip_input)
        
        card_layout.addLayout(input_layout)
        
        # Error message
        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #ef4444; margin-top: 10px; font-size: 14px; font-weight: 500;")
        self.error_label.setVisible(False)
        card_layout.addWidget(self.error_label)
        
        # Connect button
        self.connect_button = QPushButton("🚀 Connect to SigmaVPN")
        self.connect_button.setStyleSheet("""
            QPushButton {
                background-color: #2563eb;
                color: white;
                border: none;
                border-radius: 8px;
                padding: 14px;
                margin-top: 20px;
                font-size: 16px;
                font-weight: 600;
            }
            QPushButton:hover {
                background-color: #1d4ed8;
            }
            QPushButton:pressed {
                background-color: #1e40af;
            }
            QPushButton:disabled {
                background-color: #93c5fd;
            }
        """)
        self.connect_button.clicked.connect(self.handle_connect)
        card_layout.addWidget(self.connect_button)
        
        card.setLayout(card_layout)
        layout.addWidget(card, alignment=Qt.AlignCenter)
        
        self.setLayout(layout)
        
    def handle_connect(self):
        server_ip = self.server_ip_input.text()
        
        if not server_ip:
            self.error_label.setText("Please enter a server IP address")
            self.error_label.setVisible(True)
            return
            
        self.error_label.setVisible(False)
        self.connect_button.setEnabled(False)
        self.connect_button.setText("Connecting...")
        
        # Connect in a separate thread
        self.worker = ConnectionWorker(self.socket_client, server_ip)
        self.worker.finished.connect(self.handle_connection_success)
        self.worker.error.connect(self.handle_connection_error)
        self.worker.start()
        
    def handle_connection_success(self, assigned_ip):
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Connect")
        self.connected.emit(self.server_ip_input.text(), assigned_ip)
        
    def handle_connection_error(self, error):
        self.connect_button.setEnabled(True)
        self.connect_button.setText("Connect")
        self.error_label.setText(f"Failed to connect: {error}")
        self.error_label.setVisible(True)

class DeviceListItem(QWidget):
    """Custom widget for device list items"""
    
    def __init__(self, device, send_file_callback=None, parent=None):
        super().__init__(parent)
        self.device = device
        self.send_file_callback = send_file_callback
        self.init_ui()
        
    def init_ui(self):
        layout = QHBoxLayout()
        layout.setContentsMargins(12, 0, 12, 0)  # Remove vertical margins
        layout.setSpacing(12)  # Add consistent spacing between elements
        layout.setAlignment(Qt.AlignVCenter)  # Center all items vertically
        
        # Device icon
        icon_label = QLabel()
        if self.device["type"] == "laptop":
            icon_label.setText("💻")
        elif self.device["type"] == "server":
            icon_label.setText("🖥️")
        elif self.device["type"] == "phone":
            icon_label.setText("📱")
        else:
            icon_label.setText("🖨️")
        icon_label.setStyleSheet("font-size: 24px; padding: 8px;")  # Larger icon
        icon_label.setAlignment(Qt.AlignVCenter)  # Center vertically
        layout.addWidget(icon_label)
        
        # Device info - Larger container
        info_layout = QVBoxLayout()
        info_layout.setSpacing(4)  # Add spacing between name and IP
        info_layout.setContentsMargins(0, 0, 0, 0)  # Remove margins
        
        name_label = QLabel(self.device["name"])
        name_label.setWordWrap(True)  # Allow text wrapping
        name_label.setMinimumWidth(150)  # Minimum width for names
        if self.device["name"] == "This Device":
            name_label.setStyleSheet("font-weight: bold; font-size: 16px; color: #2563eb; padding: 2px;")
        else:
            name_label.setStyleSheet("font-weight: bold; font-size: 14px; color: #1e293b; padding: 2px;")
        info_layout.addWidget(name_label)
        
        ip_label = QLabel(self.device["ip"])
        ip_label.setWordWrap(True)  # Allow text wrapping
        ip_label.setMinimumWidth(120)  # Minimum width for IPs
        ip_label.setStyleSheet("color: #64748b; font-size: 12px; padding: 2px;")  # Larger font
        info_layout.addWidget(ip_label)
        
        info_widget = QWidget()
        info_widget.setLayout(info_layout)
        info_widget.setMinimumWidth(180)  # Ensure minimum width for info section
        layout.addWidget(info_widget)
        
        # Status badge
        status_label = QLabel()
        if self.device["status"] == "online":
            status_label.setText("● Online")
            status_label.setStyleSheet("""
                color: #16a34a;
                background-color: #dcfce7;
                border: 1px solid #86efac;
                border-radius: 12px;
                padding: 6px 8px;
                font-size: 14px;
                font-weight: 500;
                min-width: 60px;
            """)
        else:
            status_label.setText("● Offline")
            status_label.setStyleSheet("""
                color: #64748b;
                background-color: #f1f5f9;
                border: 1px solid #cbd5e1;
                border-radius: 12px;
                padding: 6px 12px;
                font-size: 14px;
                font-weight: 500;
                min-width: 60px;
            """)
        status_label.setAlignment(Qt.AlignVCenter)  # Center vertically
        layout.addWidget(status_label)
        
        # Send file button (only for other devices)
        if self.device["name"] != "This Device" and self.send_file_callback:
            send_file_btn = QPushButton("📁 Send File")
            send_file_btn.setStyleSheet("""
                QPushButton {
                    background-color: #2563eb;
                    color: white;
                    border: none;
                    border-radius: 8px;
                    padding: 8px 14px;
                    font-size: 13px;
                    font-weight: 500;
                    min-width: 80px;
                }
                QPushButton:hover {
                    background-color: #1d4ed8;
                }
                QPushButton:pressed {
                    background-color: #1e40af;
                }
            """)
            send_file_btn.clicked.connect(lambda: self.send_file_callback(self.device))
            layout.addWidget(send_file_btn)
        
        # Spacer
        layout.addStretch()
        
        self.setLayout(layout)
        
        # Set background and border with SigmaVPN theme
        self.setFixedHeight(50)  # Increased from 80px to 120px
        self.setStyleSheet("""
            DeviceListItem {
                background-color: white;
                border: 2px solid #e2e8f0;
                border-radius: 10px;
                margin-bottom: 10px;
            }
            DeviceListItem:hover {
                background-color: #f8fafc;
                border-color: #2563eb;
            }
        """)

class DeviceList(QWidget):
    """Widget for displaying the list of connected devices"""
    
    device_selected = pyqtSignal(dict)
    device_disconnected = pyqtSignal(str)
    device_unselected = pyqtSignal()  # New signal for when no device is selected
    
    def __init__(self, socket_client):
        super().__init__()
        self.socket_client = socket_client
        self.devices = []
        self.init_ui()
        
    def init_ui(self):
        layout = QVBoxLayout()
        
        self.list_widget = QListWidget()
        self.list_widget.setStyleSheet("""
            QListWidget {
                border: none;
                background-color: #f8fafc;
                font-size: 14px;
                border-radius: 8px;
                padding: 8px;
            }
            QListWidget::item {
                padding: 0px;
                margin: 1px;
                border-radius: 8px;
                background-color: transparent;
                min-height: 140px;
            }
            QListWidget::item:selected {
                background-color: rgba(37, 99, 235, 0.1);
                border: 2px solid #2563eb;
                border-radius: 8px;
                margin: 0px;
            }
            QListWidget::item:hover {
                background-color: rgba(37, 99, 235, 0.05);
                border-radius: 8px;
            }
            QListWidget::item:not(:last-child) {
                margin-bottom: 15px;  /* Add extra padding between items */
            }
        """)
        self.list_widget.itemClicked.connect(self.handle_item_click)
        
        # Enable background click detection
        self.list_widget.viewport().installEventFilter(self)
        
        layout.addWidget(self.list_widget)
        
        self.setLayout(layout)
        
    def eventFilter(self, obj, event):
        """Event filter to detect clicks on the background of the list widget"""
        if obj is self.list_widget.viewport() and event.type() == QEvent.MouseButtonPress:
            item = self.list_widget.itemAt(event.pos())
            if not item:
                # Clicked on empty space
                self.list_widget.clearSelection()
                self.device_unselected.emit()
                return True
        return super().eventFilter(obj, event)
        
    def update_devices(self, devices):
        self.devices = devices
        self.list_widget.clear()
        
        for device in devices:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, device["id"])
            item_widget = DeviceListItem(device, self.send_file_to_device, self)
            item.setSizeHint(item_widget.sizeHint())
            
            self.list_widget.addItem(item)
            self.list_widget.setItemWidget(item, item_widget)
            
    def handle_item_click(self, item):
        device_id = item.data(Qt.UserRole)
        device = next((d for d in self.devices if d["id"] == device_id), None)
        if device:
            self.device_selected.emit(device)
            
    def send_file_to_device(self, device):
        """Send a file to a selected device"""
        if device["name"] == "This Device":
            QMessageBox.information(self, "Info", "Cannot send file to yourself")
            return
            
        file_path, _ = QFileDialog.getOpenFileName(self, "Select File to Send")
        if not file_path:
            return
            
        try:
            # Send file in a separate thread (no progress dialog)
            def send_file_thread():
                success = self.socket_client.send_file_to_peer(device["ip"], file_path)
                # Use QMetaObject to safely call from thread
                QMetaObject.invokeMethod(self, "handle_file_send_result",
                                       Qt.QueuedConnection,
                                       Q_ARG(bool, success),
                                       Q_ARG(str, device["name"]),
                                       Q_ARG(str, os.path.basename(file_path)))
            
            threading.Thread(target=send_file_thread, daemon=True).start()
            
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to send file: {e}")

    @pyqtSlot(bool, str, str)
    def handle_file_send_result(self, success, device_name, file_name):
        """Handle the result of file sending"""
        # Show result message
        if success:
            result_msg = QMessageBox(self)
            result_msg.setIcon(QMessageBox.Information)
            result_msg.setWindowTitle("File Transfer Complete")
            result_msg.setText(f"File sent successfully!")
            result_msg.setInformativeText(f"'{file_name}' was sent to {device_name}")
            result_msg.setStandardButtons(QMessageBox.Ok)
            result_msg.exec_()
        else:
            result_msg = QMessageBox(self)
            result_msg.setIcon(QMessageBox.Critical)
            result_msg.setWindowTitle("File Transfer Failed")
            result_msg.setText(f"Failed to send file")
            result_msg.setInformativeText(f"Could not send '{file_name}' to {device_name}")
            result_msg.setStandardButtons(QMessageBox.Ok)
            result_msg.exec_()

class DeviceDetails(QWidget):
    """Widget for displaying device details"""
    
    def __init__(self):
        super().__init__()
        self.device = None
        self.init_ui()
        
    def init_ui(self):
        layout = QVBoxLayout()
        
        # Scroll area for device details
        scroll_area = QScrollArea()
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        
        scroll_content = QWidget()
        scroll_layout = QVBoxLayout(scroll_content)
        
        # Device header
        self.header_widget = QWidget()
        header_layout = QHBoxLayout()
        
        self.icon_label = QLabel()
        self.icon_label.setStyleSheet("font-size: 32px; padding: 5px;")  # Increased font size
        header_layout.addWidget(self.icon_label)
        
        header_info = QVBoxLayout()
        self.name_label = QLabel()
        self.name_label.setStyleSheet("font-size: 22px; font-weight: bold;")  # Increased font size
        header_info.addWidget(self.name_label)
        
        ip_status_layout = QHBoxLayout()
        self.ip_label = QLabel()
        self.ip_label.setStyleSheet("color: #64748b; font-size: 18px;")  # Increased font size
        ip_status_layout.addWidget(self.ip_label)
        
        self.status_label = QLabel()
        ip_status_layout.addStretch()
        
        header_info_widget = QWidget()
        header_info.addLayout(ip_status_layout)
        header_info_widget.setLayout(header_info)
        header_layout.addWidget(header_info_widget)
        
        self.header_widget.setLayout(header_layout)
        scroll_layout.addWidget(self.header_widget)
        
        # System info
        system_frame = QFrame()
        system_frame.setStyleSheet("""
            QFrame {
                background-color: white;
                border: 1px solid #e2e8f0;
                border-radius: 8px;
                padding: 15px;
            }
        """)  # Increased padding
        system_layout = QVBoxLayout()
        
        system_title = QLabel("System Information")
        system_title.setStyleSheet("font-weight: bold; margin-bottom: 12px; font-size: 18px;")  # Increased font size and margin
        system_layout.addWidget(system_title)
        
        system_grid = QGridLayout()
        system_grid.setVerticalSpacing(12)  # Increased vertical spacing
        
        # CPU
        cpu_label = QLabel("CPU:")
        cpu_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(cpu_label, 0, 0)
        self.cpu_label = QLabel()
        self.cpu_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(self.cpu_label, 0, 1)
        
        # Memory
        memory_label = QLabel("Memory:")
        memory_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(memory_label, 1, 0)
        self.memory_label = QLabel()
        self.memory_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(self.memory_label, 1, 1)
        
        # Disk
        disk_label = QLabel("Disk:")
        disk_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(disk_label, 2, 0)
        self.disk_label = QLabel()
        self.disk_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(self.disk_label, 2, 1)
        
        # Uptime
        uptime_label = QLabel("Uptime:")
        uptime_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(uptime_label, 3, 0)
        self.uptime_label = QLabel()
        self.uptime_label.setStyleSheet("font-size: 16px;")  # Increased font size
        system_grid.addWidget(self.uptime_label, 3, 1)
        
        system_layout.addLayout(system_grid)
        system_frame.setLayout(system_layout)
        
        # Network usage
        network_frame = QFrame()
        network_frame.setStyleSheet("""
            QFrame {
                background-color: white;
                border: 1px solid #e2e8f0;
                border-radius: 8px;
                padding: 15px;
                margin-top: 15px;
            }
        """)  # Increased padding and margin
        network_layout = QVBoxLayout()
        
        network_title = QLabel("Network Usage")
        network_title.setStyleSheet("font-weight: bold; margin-bottom: 12px; font-size: 18px;")  # Increased font size and margin
        network_layout.addWidget(network_title)
        
        network_grid = QGridLayout()
        network_grid.setVerticalSpacing(12)  # Increased vertical spacing
        
        # Data sent
        sent_label = QLabel("Data Sent:")
        sent_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(sent_label, 0, 0)
        self.sent_label = QLabel()
        self.sent_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(self.sent_label, 0, 1)
        
        # Data received
        received_label = QLabel("Data Received:")
        received_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(received_label, 1, 0)
        self.received_label = QLabel()
        self.received_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(self.received_label, 1, 1)
        
        # Last seen
        last_seen_label = QLabel("Last Seen:")
        last_seen_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(last_seen_label, 2, 0)
        self.last_seen_label = QLabel()
        self.last_seen_label.setStyleSheet("font-size: 16px;")  # Increased font size
        network_grid.addWidget(self.last_seen_label, 2, 1)
        
        network_layout.addLayout(network_grid)
        network_frame.setLayout(network_layout)
        
        # Add frames to scroll layout
        scroll_layout.addWidget(system_frame)
        scroll_layout.addWidget(network_frame)
        scroll_layout.addStretch()
        
        scroll_content.setLayout(scroll_layout)
        scroll_area.setWidget(scroll_content)
        layout.addWidget(scroll_area)
        
        self.setLayout(layout)
        
        # Hide until a device is selected
        self.header_widget.setVisible(False)
        system_frame.setVisible(False)
        network_frame.setVisible(False)
        
        # Store frames for later visibility control
        self.system_frame = system_frame
        self.network_frame = network_frame
        
        # Empty state message
        self.empty_state = QLabel("Select a device to view details")
        self.empty_state.setAlignment(Qt.AlignCenter)
        self.empty_state.setStyleSheet("color: #64748b; font-size: 16px; padding: 40px;")
        layout.addWidget(self.empty_state)
        
    def update_device(self, device):
        self.device = device
        
        # Update header
        if device["type"] == "laptop":
            self.icon_label.setText("💻")
        elif device["type"] == "server":
            self.icon_label.setText("🖥️")
        elif device["type"] == "phone":
            self.icon_label.setText("📱")
        else:
            self.icon_label.setText("🖨️")
            
        self.name_label.setText(device["name"])
        self.ip_label.setText(device["ip"])
        
        if device["status"] == "online":
            self.status_label.setText("● Online")
            self.status_label.setStyleSheet("""
                color: #16a34a;
                background-color: #dcfce7;
                border: 1px solid #86efac;
                border-radius: 10px;
                padding: 4px 10px;
                font-size: 16px;
            """)  # Increased padding and font size
        else:
            self.status_label.setText("● Offline")
            self.status_label.setStyleSheet("""
                color: #64748b;
                background-color: #f1f5f9;
                border: 1px solid #cbd5e1;
                border-radius: 10px;
                padding: 4px 10px;
                font-size: 16px;
            """)  # Increased padding and font size
            
        # Update system info (using mock data for demo)
        self.cpu_label.setText(MOCK_SYSTEM_INFO["cpu"])
        self.memory_label.setText(MOCK_SYSTEM_INFO["memory"])
        self.disk_label.setText(MOCK_SYSTEM_INFO["disk"])
        self.uptime_label.setText(MOCK_SYSTEM_INFO["uptime"])
        
        # Update network usage
        self.sent_label.setText(MOCK_SYSTEM_INFO["networkUsage"]["sent"])
        self.received_label.setText(MOCK_SYSTEM_INFO["networkUsage"]["received"])
        self.last_seen_label.setText(device["lastSeen"])
        
        # Show all widgets
        self.header_widget.setVisible(True)
        self.system_frame.setVisible(True)
        self.network_frame.setVisible(True)
        self.empty_state.setVisible(False)
        
    def clear(self):
        self.device = None
        self.header_widget.setVisible(False)
        self.system_frame.setVisible(False)
        self.network_frame.setVisible(False)
        self.empty_state.setVisible(True)

class Dashboard(QWidget):
    """Dashboard widget showing connected devices and details"""
    
    disconnected = pyqtSignal()
    
    def __init__(self, socket_client, server_ip, assigned_ip):
        super().__init__()
        self.socket_client = socket_client
        self.server_ip = server_ip
        self.assigned_ip = assigned_ip
        self.devices = []
        self.selected_device = None
        self.init_ui()
        self.load_devices()
        # Connect peer_added signal to update slot
        if hasattr(self.socket_client, 'peer_added'):
            self.socket_client.peer_added.connect(self.handle_new_peer)
            self.socket_client.peer_disconnected.connect(self.handle_peer_disconnected)
            self.socket_client.file_received.connect(self.show_file_received_notification)

    @pyqtSlot(str, str)
    def show_file_received_notification(self, sender_name, file_path):
        """Show notification when a file is received"""
        msg = QMessageBox(self)
        msg.setIcon(QMessageBox.Information)
        msg.setWindowTitle("File Received")
        msg.setText(f"Received a file from {sender_name}")
        msg.setInformativeText(f"File saved to: {file_path}")
        
        # Add buttons
        open_button = msg.addButton("Open File", QMessageBox.ActionRole)
        open_folder_button = msg.addButton("Open Folder", QMessageBox.ActionRole)
        msg.addButton(QMessageBox.Ok)
        
        result = msg.exec_()
        
        if msg.clickedButton() == open_button:
            try:
                if os.name == 'nt':  # Windows
                    os.startfile(file_path)
                else:
                    subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', file_path])
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Could not open file: {e}")
        elif msg.clickedButton() == open_folder_button:
            try:
                folder_path = os.path.dirname(file_path)
                if os.name == 'nt':  # Windows
                    subprocess.run(['explorer', folder_path])
                else:
                    subprocess.run(['open' if sys.platform == 'darwin' else 'xdg-open', folder_path])
            except Exception as e:
                QMessageBox.warning(self, "Error", f"Could not open folder: {e}")

    def send_file_to_device(self, device):
        """Send a file to a selected device"""
        if device["name"] == "This Device":
            QMessageBox.information(self, "Info", "Cannot send file to yourself")
            return
            
        file_path, _ = QFileDialog.getOpenFileName(self, "Select File to Send")
        if not file_path:
            return
            
        try:
            # Send file in a separate thread (no progress dialog)
            def send_file_thread():
                success = self.socket_client.send_file_to_peer(device["ip"], file_path)
                # Use QMetaObject to safely call from thread
                QMetaObject.invokeMethod(self, "handle_file_send_result",
                                       Qt.QueuedConnection,
                                       Q_ARG(bool, success),
                                       Q_ARG(str, device["name"]),
                                       Q_ARG(str, os.path.basename(file_path)))
            
            threading.Thread(target=send_file_thread, daemon=True).start()
            
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Failed to send file: {e}")

    @pyqtSlot(bool, str, str)
    def handle_file_send_result(self, success, device_name, file_name):
        """Handle the result of file sending"""
        # Show result message
        if success:
            result_msg = QMessageBox(self)
            result_msg.setIcon(QMessageBox.Information)
            result_msg.setWindowTitle("File Transfer Complete")
            result_msg.setText(f"File sent successfully!")
            result_msg.setInformativeText(f"'{file_name}' was sent to {device_name}")
            result_msg.setStandardButtons(QMessageBox.Ok)
            result_msg.exec_()
        else:
            result_msg = QMessageBox(self)
            result_msg.setIcon(QMessageBox.Critical)
            result_msg.setWindowTitle("File Transfer Failed")
            result_msg.setText(f"Failed to send file")
            result_msg.setInformativeText(f"Could not send '{file_name}' to {device_name}")
            result_msg.setStandardButtons(QMessageBox.Ok)
            result_msg.exec_()

    def init_ui(self):
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)  # Remove margins
        
        # Header - MADE SHORTER
        header = QWidget()
        header.setFixedHeight(40)  # Reduced height significantly
        header.setStyleSheet("""
            background-color: white;
            border-bottom: 1px solid #e2e8f0;
        """)
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(10, 0, 10, 0)  # Reduced vertical margins
        
        # Logo and title
        logo_layout = QHBoxLayout()
        logo_label = QLabel()
        logo_path = os.path.join(os.path.dirname(__file__), "logo.jpg")
        pixmap = QPixmap(logo_path)
        scaled_pixmap = pixmap.scaled(30, 30, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        logo_label.setPixmap(scaled_pixmap)
        logo_layout.addWidget(logo_label)
        
        title_label = QLabel("SigmaVPN")
        title_label.setStyleSheet("font-size: 18px; font-weight: bold; color: #2563eb;")  # SigmaVPN blue
        logo_layout.addWidget(title_label)
        
        header_layout.addLayout(logo_layout)
        
        # User and disconnect button
        user_layout = QHBoxLayout()
        
        user_label = QLabel("👤 User")
        user_label.setStyleSheet("font-size: 14px; color: #16a34a; font-weight: 500;")  # Green to show connected
        user_layout.addWidget(user_label)
        
        disconnect_button = QPushButton("Disconnect")
        disconnect_button.setStyleSheet("""
            QPushButton {
                background-color: white;
                border: 2px solid #ef4444;
                border-radius: 6px;
                padding: 6px 12px;
                font-size: 13px;
                font-weight: 500;
                color: #ef4444;
            }
            QPushButton:hover {
                background-color: #ef4444;
                color: white;
            }
        """)  # Red disconnect button theme
        disconnect_button.clicked.connect(self.handle_disconnect)
        user_layout.addWidget(disconnect_button)
        
        header_layout.addLayout(user_layout)
        header.setLayout(header_layout)
        
        layout.addWidget(header)
        
        # Main content
        content_layout = QHBoxLayout()
        content_layout.setContentsMargins(10, 10, 10, 10)  # Add some padding
        
        # Network card
        network_card = QFrame()
        network_card.setStyleSheet("""
            QFrame {
                background-color: white;
                border: 1px solid #e2e8f0;
                border-radius: 8px;
            }
        """)
        network_layout = QVBoxLayout()
        
        # Network header
        network_header = QWidget()
        network_header_layout = QHBoxLayout()
        
        network_title = QLabel("Network")
        network_title.setStyleSheet("font-size: 18px; font-weight: bold;")
        network_header_layout.addWidget(network_title)
        network_desc = QLabel(f"Connected to {self.server_ip} • Your IP: {self.assigned_ip}")
        network_desc.setStyleSheet("color: #64748b; font-size: 14px;")
        network_header_layout.addWidget(network_desc)
        network_header_layout.addStretch()
        
        self.refresh_button = QPushButton("Refresh")
        self.refresh_button.setStyleSheet("""
            QPushButton {
                background-color: white;
                border: 1px solid #e2e8f0;
                border-radius: 4px;
                padding: 5px 10px;
                font-size: 14px;
            }
            QPushButton:hover {
                background-color: #f1f5f9;
            }
        """)  # Increased font size
        self.refresh_button.clicked.connect(self.load_devices)
        network_header_layout.addWidget(self.refresh_button)
        
        network_header.setLayout(network_header_layout)
        network_layout.addWidget(network_header)
        
        # Tabs
        tabs = QTabWidget()
        tabs.setStyleSheet("""
            QTabWidget::pane {
                border: none;
            }
            QTabBar::tab {
                background-color: white;
                padding: 8px 16px;
                margin-right: 4px;
                font-size: 14px;
            }
            QTabBar::tab:selected {
                border-bottom: 2px solid #3b82f6;
                color: #3b82f6;
            }
            QTabBar::tab:hover:!selected {
                background-color: #f1f5f9;
                border-color: #e2e8f0;
            }
        """)  # Increased font size
        
        # Devices tab
        self.device_list = DeviceList(self.socket_client)
        self.device_list.device_selected.connect(self.handle_device_selected)
        self.device_list.device_disconnected.connect(self.handle_device_disconnected)
        self.device_list.device_unselected.connect(self.handle_device_unselected)
        tabs.addTab(self.device_list, "💻 Devices")
        
        # Details tab
        self.device_details = DeviceDetails()
        tabs.addTab(self.device_details, "ℹ️ Details")
        
        network_layout.addWidget(tabs)
        network_card.setLayout(network_layout)
        
        # Connection info card
        info_card = QFrame()
        info_card.setStyleSheet("""
            QFrame {
                background-color: white;
                border: 1px solid #e2e8f0;
                border-radius: 8px;
            }
        """)
        info_layout = QVBoxLayout()
        
        info_title = QLabel("Connection Info")
        info_title.setStyleSheet("font-size: 18px; font-weight: bold;")  # Kept larger font size
        info_layout.addWidget(info_title)
        
        # Server info
        server_section = QWidget()
        server_layout = QVBoxLayout()
        
        server_label = QLabel("Server")
        server_label.setStyleSheet("color: #64748b; font-size: 14px;")  # Increased font size
        server_layout.addWidget(server_label)
        
        server_value = QLabel(f"🖥️ {self.server_ip}")
        server_value.setStyleSheet("font-size: 18px;")  # Increased font size significantly
        server_layout.addWidget(server_value)
        
        server_section.setLayout(server_layout)
        info_layout.addWidget(server_section)
        
        # Separator
        separator1 = QFrame()
        separator1.setFrameShape(QFrame.HLine)
        separator1.setFrameShadow(QFrame.Sunken)
        separator1.setStyleSheet("background-color: #e2e8f0;")
        info_layout.addWidget(separator1)
        
        # Your device info
        device_section = QWidget()
        device_layout = QVBoxLayout()
        device_label = QLabel("Your Device")
        device_label.setStyleSheet("color: #64748b; font-size: 14px;")
        device_layout.addWidget(device_label)
        device_value = QLabel(f"💻 {self.assigned_ip}")
        device_value.setStyleSheet("font-size: 18px; font-weight: bold;")
        device_layout.addWidget(device_value)
        device_section.setLayout(device_layout)
        info_layout.addWidget(device_section)
        
        # Separator
        separator2 = QFrame()
        separator2.setFrameShape(QFrame.HLine)
        separator2.setFrameShadow(QFrame.Sunken)
        separator2.setStyleSheet("background-color: #e2e8f0;")
        info_layout.addWidget(separator2)
        
        # Network status
        status_section = QWidget()
        status_layout = QVBoxLayout()
        
        status_label = QLabel("Network Status")
        status_label.setStyleSheet("color: #64748b; font-size: 14px;")  # Increased font size
        status_layout.addWidget(status_label)
        
        status_value = QLabel("● Connected")
        status_value.setStyleSheet("""
            color: #16a34a;
            background-color: #dcfce7;
            border: 1px solid #86efac;
            border-radius: 10px;
            padding: 4px 10px;
            font-size: 16px;
        """)  # Increased padding and font size
        status_layout.addWidget(status_value)
        
        status_section.setLayout(status_layout)
        info_layout.addWidget(status_section)
        
        info_layout.addStretch()
        info_card.setLayout(info_layout)
        
        # Add cards to content layout
        content_splitter = QSplitter(Qt.Horizontal)
        content_splitter.addWidget(network_card)
        content_splitter.addWidget(info_card)
        content_splitter.setSizes([700, 300])  # Set initial sizes
        
        content_layout.addWidget(content_splitter)
        layout.addLayout(content_layout)
        
        self.setLayout(layout)
        
        # Install event filter to detect clicks on the background
        self.installEventFilter(self)
        
    def eventFilter(self, obj, event):
        """Event filter to detect clicks on the background"""
        if event.type() == QEvent.MouseButtonPress:
            # Check if the click is on the background (not on a widget)
            child = self.childAt(event.pos())
            if not child or child == self:
                # Clear device selection
                self.device_list.list_widget.clearSelection()
                self.handle_device_unselected()
                return True
        return super().eventFilter(obj, event)
        
    def load_devices(self):
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Refreshing...")
        
        # Load devices in a separate thread
        self.worker = DeviceListWorker(self.socket_client)
        self.worker.finished.connect(self.update_devices)
        self.worker.start()
        
    def update_devices(self, devices):
        self.devices = devices
        self.device_list.update_devices(devices)
        self.refresh_button.setEnabled(True)
        self.refresh_button.setText("Refresh")
        
    def handle_device_selected(self, device):
        self.selected_device = device
        self.device_details.update_device(device)
        
    def handle_device_unselected(self):
        """Handle when no device is selected"""
        self.selected_device = None
        self.device_details.clear()
        
    def handle_device_disconnected(self, device_id):
        # Remove device from list
        self.devices = [d for d in self.devices if d["id"] != device_id]
        self.device_list.update_devices(self.devices)
        
        # Clear details if the disconnected device was selected
        if self.selected_device and self.selected_device["id"] == device_id:
            self.selected_device = None
            self.device_details.clear()
            
    def handle_peer_disconnected(self, peer_key):
        """Handle when a peer disconnects"""
        # Remove device from list
        self.devices = [d for d in self.devices if d.get("public_key") != peer_key]
        self.device_list.update_devices(self.devices)
        
        # Clear details if the disconnected device was selected
        if self.selected_device and self.selected_device.get("public_key") == peer_key:
            self.selected_device = None
            self.device_details.clear()

    def handle_new_peer(self, peer):
        # Immediately refresh device list when a new peer is added
        self.load_devices()

    def handle_disconnect(self):
        reply = QMessageBox.question(
            self, 
            "Disconnect", 
            "Are you sure you want to disconnect from the VPN?",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No
        )
        
        if reply == QMessageBox.Yes:
            self.socket_client.disconnect()
            self.disconnected.emit()

class MainWindow(QMainWindow):
    """Main application window"""
    
    def __init__(self):
        super().__init__()
        self.socket_client = SocketClient()
        self.init_ui()
        
    def init_ui(self):
        self.setWindowTitle("SigmaVPN - Secure P2P VPN")
        self.setMinimumSize(1000, 600)
        
        # Main widget
        self.main_widget = QStackedWidget()
        
        # Connection screen
        self.connection_screen = ConnectionScreen(self.socket_client)
        self.connection_screen.connected.connect(self.handle_connected)
        self.main_widget.addWidget(self.connection_screen)
        
        self.setCentralWidget(self.main_widget)
        
    def handle_connected(self, server_ip, assigned_ip):
        # Create dashboard
        self.dashboard = Dashboard(self.socket_client, server_ip, assigned_ip)
        self.dashboard.disconnected.connect(self.handle_disconnected)
        self.main_widget.addWidget(self.dashboard)
        
        # Switch to dashboard
        self.main_widget.setCurrentWidget(self.dashboard)
        
    def handle_disconnected(self):
        # Remove dashboard
        self.main_widget.removeWidget(self.dashboard)
        
        # Switch back to connection screen
        self.main_widget.setCurrentWidget(self.connection_screen)

def main():
    # Elevate before starting the UI - this must happen before creating QApplication
    try:
        elevate()
        print("[+] Elevated privileges successfully")
    except Exception as e:
        # Create a minimal message box without QApplication for elevation error
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, f"Failed to elevate privileges: {e}\n\nThe application requires administrator privileges to work properly.", "SigmaVPN - Elevation Error", 0x10)
        sys.exit(1)

    app = QApplication(sys.argv)
    
    # Set application style
    app.setStyle("Fusion")
    
    # Set SigmaVPN global stylesheet with signature theme
    app.setStyleSheet("""
        QWidget {
            font-family: 'Segoe UI', 'Arial', sans-serif;
        }
        QMainWindow {
            background-color: #f8fafc;
        }
        QMessageBox {
            font-size: 14px;
            background-color: white;
        }
        QMessageBox QPushButton {
            padding: 8px 16px;
            font-size: 14px;
            border-radius: 6px;
            border: 1px solid #e2e8f0;
            background-color: white;
        }
        QMessageBox QPushButton:hover {
            background-color: #f1f5f9;
            border-color: #2563eb;
        }
        QMessageBox QPushButton[text="OK"], 
        QMessageBox QPushButton[text="Yes"] {
            background-color: #2563eb;
            color: white;
            border-color: #2563eb;
        }
        QMessageBox QPushButton[text="OK"]:hover, 
        QMessageBox QPushButton[text="Yes"]:hover {
            background-color: #1d4ed8;
        }
        QFrame {
            border-radius: 8px;
        }
        QTabWidget::pane {
            border: none;
            background-color: white;
            border-radius: 8px;
        }
        QTabBar::tab {
            background-color: white;
            padding: 10px 18px;
            margin-right: 4px;
            font-size: 14px;
            font-weight: 500;
            border-radius: 6px 6px 0 0;
            border: 2px solid transparent;
        }
        QTabBar::tab:selected {
            background-color: #2563eb;
            color: white;
            border-bottom: 2px solid #2563eb;
        }
        QTabBar::tab:hover:!selected {
            background-color: #f1f5f9;
            border-color: #e2e8f0;
        }
    """)
    
    window = MainWindow()
    window.show()
    
    sys.exit(app.exec_())

if __name__ == "__main__":
    main()
