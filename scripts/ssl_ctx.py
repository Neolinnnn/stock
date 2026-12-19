"""共用 TLS 設定：照樣驗證憑證，只拿掉嚴格模式對 Subject Key Identifier 的要求。

證交所／櫃買的憑證缺 SKI，Python 3.13 起預設的 VERIFY_X509_STRICT 會拒絕。
過去各處失敗後改成完全不驗證再抓，等於對中間人不設防；改為一律用這份設定。
httpx 用 verify=SSL_CTX，urllib 用 context=SSL_CTX。
"""
import ssl

import certifi

SSL_CTX = ssl.create_default_context()
SSL_CTX.load_verify_locations(certifi.where())   # 沿用 httpx 預設的信任清單（certifi 為 httpx 依賴）
SSL_CTX.verify_flags &= ~ssl.VERIFY_X509_STRICT
