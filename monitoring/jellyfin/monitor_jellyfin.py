from scapy.all import sniff, TCP, IP
from subprocess import run

NUC_MAC = "1c:69:7a:62:3d:6d"
NUC_IP = "192.168.1.15"
JELLYFIN_PORT = 8096

def packet_handler(pkt):
    if TCP in pkt and pkt[TCP].dport == JELLYFIN_PORT:
        print(f"Detected Jellyfin request from {pkt[IP].src}")
        run(["wakeonlan", NUC_MAC])

sniff(filter=f"tcp and dst host {NUC_IP} and dst port {JELLYFIN_PORT}", prn=packet_handler)
