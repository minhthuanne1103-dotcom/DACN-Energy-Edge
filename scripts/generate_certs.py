import os
import base64
import hashlib
import datetime
import ipaddress
from cryptography import x509
from cryptography.x509.oid import NameOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa

os.makedirs("./certs", exist_ok=True)
os.makedirs("./mosquitto/config", exist_ok=True)


def load_env(path=".env"):
    env = {}
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def mosquitto_pbkdf2_sha512(password: str, iterations: int = 101) -> str:
    """Tao ma bam mat khau dinh dang $7$ PBKDF2-SHA512 tuong thich Eclipse Mosquitto 2.0."""
    salt = os.urandom(12)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations, dklen=64)
    b64_salt = base64.b64encode(salt).decode("ascii")
    b64_dk = base64.b64encode(dk).decode("ascii")
    return f"$7${iterations}${b64_salt}${b64_dk}"


def generate_tls_certs(lan_ip: str = None):
    now = datetime.datetime.now(datetime.timezone.utc)

    # 1. Root CA
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    ca_subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Industrial Edge Energy Security"),
        x509.NameAttribute(NameOID.COMMON_NAME, "EdgeRootCA"),
    ])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_subject)
        .issuer_name(ca_subject)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=730))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True,
                crl_sign=True, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # 2. Server Certificate with SANs (Docker DNS + Localhost + Optional LAN IP for ESP32)
    server_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    server_subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Industrial Edge Energy Security"),
        x509.NameAttribute(NameOID.COMMON_NAME, "mosquitto"),
    ])
    san_entries = [
        x509.DNSName("localhost"),
        x509.DNSName("mosquitto"),
        x509.DNSName("edge_mosquitto"),
        x509.DNSName("host.docker.internal"),
        x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
    ]
    if lan_ip:
        try:
            san_entries.append(x509.IPAddress(ipaddress.IPv4Address(lan_ip)))
        except ValueError:
            pass

    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_subject)
        .issuer_name(ca_subject)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=365))
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    with open("./certs/ca.crt", "wb") as f:
        f.write(ca_cert.public_bytes(serialization.Encoding.PEM))
    with open("./certs/server.crt", "wb") as f:
        f.write(server_cert.public_bytes(serialization.Encoding.PEM))
    with open("./certs/server.key", "wb") as f:
        f.write(
            server_key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.TraditionalOpenSSL,
                encryption_algorithm=serialization.NoEncryption(),
            )
        )
    print(f"[OK] Da tao chung chi TLS (ca.crt, server.crt, server.key) voi SAN bao gom LAN IP={lan_ip}")


def generate_mosquitto_passwd(env: dict):
    users = [
        (env.get("MQTT_USER_GATEWAY", "edge_gateway"), env.get("MQTT_PASS_GATEWAY", "GwEdge@2026!")),
        (env.get("MQTT_USER_AI", "ai_engine"), env.get("MQTT_PASS_AI", "AiEdge@2026!")),
        (env.get("MQTT_USER_RELAY", "iot_relay"), env.get("MQTT_PASS_RELAY", "RelayEdge@2026!")),
        (env.get("MQTT_USER_OPERATOR", "operator_cli"), env.get("MQTT_PASS_OPERATOR", "OperEdge@2026!")),
    ]
    lines = [f"{u}:{mosquitto_pbkdf2_sha512(p)}" for u, p in users]
    with open("./mosquitto/config/passwd", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[OK] Da tao file xac thuc ./mosquitto/config/passwd cho {len(users)} tai khoan phan quyen ACL.")


if __name__ == "__main__":
    cfg = load_env()
    generate_tls_certs(cfg.get("LAN_BROKER_IP"))
    generate_mosquitto_passwd(cfg)
