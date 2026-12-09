"""服务号消息的签名校验、AES 解密和 XML 解析。

算法见官方「消息加解密说明」：
- 签名：sha1(sorted([token, timestamp, nonce, (encrypt)]) 拼接)
- 密钥：base64(EncodingAESKey + "=")，32 字节；IV 取前 16 字节；AES-256-CBC，PKCS#7 按 32 字节补位
- 明文：16 字节随机串 + 4 字节网络序长度 + 消息 XML + appid
"""

import base64
import hashlib
import hmac
import struct

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from defusedxml import ElementTree


class SignatureError(Exception):
    pass


def _sha1_sign(*parts: str) -> str:
    return hashlib.sha1("".join(sorted(parts)).encode("utf-8")).hexdigest()


def check_signature(token: str, signature: str, timestamp: str, nonce: str) -> bool:
    """URL 上的签名。Token 为空时签名谁都算得出来，一律不通过。"""
    if not (token and signature and timestamp and nonce):
        return False
    return hmac.compare_digest(_sha1_sign(token, timestamp, nonce), signature)


def fresh(timestamp: str, window: int = 600) -> bool:
    """推送的时间戳在 10 分钟以内：旧的签名被人从日志里拿到也不能拿来重放。"""
    import time

    try:
        return abs(time.time() - int(timestamp)) <= window
    except (TypeError, ValueError):
        return False


def decrypt(
    *, token: str, aes_key: str, appid: str, encrypt: str, msg_signature: str, timestamp: str, nonce: str
) -> str:
    if not hmac.compare_digest(_sha1_sign(token, timestamp, nonce, encrypt), msg_signature or ""):
        raise SignatureError("msg_signature 不匹配")
    key = base64.b64decode(aes_key + "=")
    decryptor = Cipher(algorithms.AES(key), modes.CBC(key[:16])).decryptor()
    plain = decryptor.update(base64.b64decode(encrypt)) + decryptor.finalize()
    pad = plain[-1]
    if pad < 1 or pad > 32:
        raise SignatureError("补位不合法")
    content = plain[16:-pad]
    (xml_len,) = struct.unpack(">I", content[:4])
    xml = content[4 : 4 + xml_len].decode("utf-8")
    from_appid = content[4 + xml_len :].decode("utf-8")
    if from_appid != appid:
        raise SignatureError("appid 不匹配")
    return xml


def parse_xml(xml: str | bytes) -> dict[str, str]:
    """把 <xml><ToUserName>..</ToUserName>...</xml> 解析成平铺的 dict。"""
    root = ElementTree.fromstring(xml)
    return {child.tag: (child.text or "") for child in root}
