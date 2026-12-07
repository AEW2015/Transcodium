"""Small RTMP publish-session driver for the localhost interoperability fixture."""

from dataclasses import dataclass, field
import os
import struct


CHUNK_SIZE = 128


def read_exact(connection, count):
    data = bytearray()
    while len(data) < count:
        fragment = connection.recv(count - len(data))
        if not fragment:
            raise EOFError("RTMP receiver closed the connection")
        data.extend(fragment)
    return bytes(data)


def string_data(text):
    encoded = text.encode()
    return struct.pack(">H", len(encoded)) + encoded


def amf(value):
    if isinstance(value, str):
        return b"\x02" + string_data(value)
    if isinstance(value, dict):
        return b"\x03" + b"".join(string_data(key) + amf(item) for key, item in value.items()) + b"\x00\x00\x09"
    if value is None:
        return b"\x05"
    return b"\x00" + struct.pack(">d", value)


def send_command(connection, values, stream=0):
    body = b"".join(amf(value) for value in values)
    header = b"\x03\x00\x00\x00" + len(body).to_bytes(3, "big") + b"\x14" + stream.to_bytes(4, "little")
    connection.sendall(header + body[:CHUNK_SIZE])
    for offset in range(CHUNK_SIZE, len(body), CHUNK_SIZE):
        connection.sendall(b"\xc3" + body[offset:offset + CHUNK_SIZE])


@dataclass
class IncomingMessage:
    size: int = 0
    kind: int = 0
    extended: bool = False
    data: bytearray = field(default_factory=bytearray)


class CommandReplies:
    def __init__(self, connection):
        self.connection = connection
        self.chunk_size = CHUNK_SIZE
        self.messages = {}

    def receive(self):
        connection = self.connection
        while True:
            basic = read_exact(connection, 1)[0]
            format_id, chunk_stream = basic >> 6, basic & 63
            if chunk_stream < 2:
                chunk_stream = 64 + int.from_bytes(read_exact(connection, 1 + chunk_stream), "little")
            if format_id == 0:
                self.messages[chunk_stream] = IncomingMessage()
            message = self.messages.get(chunk_stream)
            if message is None:
                raise ValueError("RTMP continuation without an initial message")
            if format_id < 3:
                fields = read_exact(connection, (11, 7, 3)[format_id])
                message.extended = fields[:3] == b"\xff" * 3
                if format_id < 2:
                    message.size = int.from_bytes(fields[3:6], "big")
                    message.kind = fields[6]
                message.data.clear()
            elif len(message.data) == message.size:
                message.data.clear()
            if message.extended:
                read_exact(connection, 4)
            if message.size > 1024 * 1024:
                raise ValueError("unbounded RTMP response")
            message.data.extend(read_exact(connection, min(self.chunk_size, message.size - len(message.data))))
            if len(message.data) == message.size:
                if message.kind == 1:
                    self.chunk_size = int.from_bytes(message.data, "big")
                    if not 1 <= self.chunk_size <= 1024 * 1024:
                        raise ValueError("invalid advertised RTMP chunk size")
                else:
                    return message.kind, bytes(message.data)

    def result(self, transaction):
        while True:
            kind, body = self.receive()
            if kind != 20 or body[:1] != b"\x02" or len(body) < 3:
                continue
            length = int.from_bytes(body[1:3], "big")
            method, rest = body[3:3 + length], body[3 + length:]
            if rest[:1] != b"\x00" or len(rest) < 9:
                raise ValueError("missing RTMP AMF transaction number")
            if struct.unpack_from(">d", rest, 1)[0] != transaction:
                continue
            if method == b"_error":
                raise ValueError(f"RTMP command transaction {transaction} was rejected")
            if method == b"_result":
                return rest[9:]


def publish(connection, url):
    client_hello = b"\x00" * 8 + os.urandom(1528)
    connection.sendall(b"\x03" + client_hello)
    server_hello = read_exact(connection, 3073)
    if server_hello[0] != 3:
        raise ValueError("RTMP receiver rejected version 3")
    connection.sendall(server_hello[1:1537])
    replies = CommandReplies(connection)
    send_command(connection, ["connect", 1, {
        "app": "live", "tcUrl": url, "flashVer": "FMLE/3.0",
        "capabilities": 15, "videoCodecs": 128, "objectEncoding": 0,
    }])
    replies.result(1)
    send_command(connection, ["createStream", 2, None])
    result = replies.result(2)
    if result[:2] != b"\x05\x00" or len(result) < 10:
        raise ValueError("RTMP createStream did not return a stream ID")
    stream = int(struct.unpack_from(">d", result, 2)[0])
    if stream < 1:
        raise ValueError("invalid RTMP message stream ID")
    send_command(connection, ["publish", 0, None, "transcodium", "live"], stream)
    return stream
