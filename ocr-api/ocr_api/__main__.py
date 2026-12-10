"""`python -m ocr_api` : serveur autonome (uvicorn, extra `serveur`)."""

import uvicorn

from ocr_api.app import create_app

if __name__ == "__main__":
    uvicorn.run(create_app(), host="0.0.0.0", port=8000, proxy_headers=True, forwarded_allow_ips="*")
