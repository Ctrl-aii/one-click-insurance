"""One explicitly requested live guest turn; temporary empty databases, no credentials printed."""
import argparse
import os
from pathlib import Path
import sys
import tempfile

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-one",action="store_true",help="Разрешить реальный платный/квотируемый запрос.")
    args=parser.parse_args()
    if not args.live_one:
        parser.exit(0,"Ничего не отправлено. Для живой проверки явно укажите --live-one.\n")
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
    with tempfile.TemporaryDirectory() as d:
        folder=Path(d)
        # Precreate before backend import: prevent accidental migration of any existing local DB.
        for key,name in (("PRODUCT_DATABASE_PATH","product.sqlite3"),("LEGACY_DATABASE_PATH","legacy.sqlite3")):
            path=folder/name;path.touch();os.environ[key]=str(path)
        from backend.server import app
        from tests.asgi_client import ASGITestClient
        with ASGITestClient(app) as c:
            r=c.post("/api/mvp/assistant",headers={"X-Requested-With":"XMLHttpRequest"},
                     json={"question":"Как на главной выбрать дату вылета?","external_ai_consent":True})
            if r.status_code != 200:
                raise SystemExit(f"Приложение ответило HTTP {r.status_code}; тело не выводится.")
            body=r.json()
            print(body.get("mode"),body.get("mode_reason"),body.get("model_trace"))
            print(body.get("answer",""))
if __name__=="__main__":main()
