#!/usr/bin/env python3
"""Pack a folder into a signed Chrome extension (CRX3) using only Python and the openssl command.

Usage: make_crx.py <extension-folder> <private-key.pem> <output.crx>
Prints the extension ID. The same key always gives the same ID, so keep the key file.
"""
import hashlib
import io
import os
import struct
import subprocess
import sys
import tempfile
import zipfile


def varint(value):
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def field(number, payload):
    """A length-delimited protobuf field."""
    return varint(number << 3 | 2) + varint(len(payload)) + payload


def zip_folder(folder):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                path = os.path.join(root, name)
                info = zipfile.ZipInfo(os.path.relpath(path, folder), date_time=(2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                with open(path, "rb") as file:
                    archive.writestr(info, file.read())
    return buffer.getvalue()


def public_key(key_path):
    return subprocess.run(
        ["openssl", "rsa", "-in", key_path, "-pubout", "-outform", "DER"],
        check=True, capture_output=True,
    ).stdout


def extension_id(der):
    return "".join(chr(ord("a") + int(char, 16)) for char in hashlib.sha256(der).hexdigest()[:32])


def sign(key_path, data):
    with tempfile.NamedTemporaryFile() as message:
        message.write(data)
        message.flush()
        return subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", key_path, message.name],
            check=True, capture_output=True,
        ).stdout


def main(folder, key_path, output):
    der = public_key(key_path)
    crx_id = hashlib.sha256(der).digest()[:16]
    archive = zip_folder(folder)
    signed_data = field(1, crx_id)                                  # SignedData.crx_id
    message = b"CRX3 SignedData\x00" + struct.pack("<I", len(signed_data)) + signed_data + archive
    proof = field(1, der) + field(2, sign(key_path, message))      # AsymmetricKeyProof
    header = field(2, proof) + field(10000, signed_data)           # CrxFileHeader
    with open(output, "wb") as file:
        file.write(b"Cr24" + struct.pack("<II", 3, len(header)) + header + archive)
    print(extension_id(der))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
