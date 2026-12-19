import json
import ssl
import socket
import tempfile
import sys
import io
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch
from contextlib import ExitStack
from urllib.request import Request

from backend import gigachat_client as gc
from tests.assistant_authorship import live_checked as live


class _FakeResponse:
    status=200
    headers={"X-Request-ID":"synthetic"}
    def __init__(self): self.data=json.dumps({"object":"chat.completion","model":"synthetic-local",
                        "choices":[{"message":{"content":"Диагностический ответ."}}],
                        "usage":{"prompt_tokens":250,"completion_tokens":12,"total_tokens":262}}).encode()
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def read(self,n): return self.data[:n]


class MeterTests(TestCase):
    def test_redactor(self):
        for example in ("Bearer internal-example-token","Basic short-token","sample@example.invalid","+7 900 000 00 00"):
            self.assertNotIn(example,live.clean(example))
        self.assertEqual(live.clean("Учебная сумма 1 250 ₽"),"Учебная сумма 1 250 ₽")

    def test_single_actual_https_attempt_and_counters(self):
        context=ssl.create_default_context()
        b=live.Budget(1,2,100,10)
        called=[]
        class Open:
            def open(self,req,timeout):
                called.append(req.full_url)
                self.payload=json.loads(req.data)
                assert self.payload["max_tokens"]==100
                return _FakeResponse()
        with ExitStack() as st:
            st.enter_context(patch.object(socket.socket,"connect",side_effect=AssertionError("network denied")))
            live.strict_transport(b,st,gc,open_factory=lambda _:Open())
            def req(url=live.CHAT):
                return Request(url,data=json.dumps({"model":"fixture","max_tokens":900}).encode(),method="POST")
            with gc.urlopen(req(),timeout=20,context=context) as stream:
                self.assertEqual("chat.completion",json.load(stream)["object"])
            with self.assertRaisesRegex(gc.GigaChatError,"лимит"):
                gc.urlopen(req(),timeout=20,context=context)
            with self.assertRaises(gc.GigaChatError):
                gc.urlopen(req("https://example.invalid"),timeout=20,context=context)
        self.assertEqual([live.CHAT],called)
        self.assertEqual(100,b.reserved_output)
        self.assertEqual(262,b.events[0]["usage"]["total_tokens"])

    def test_tls_and_nonprovider_urls_rejected_before_count(self):
        b=live.Budget(1,2,100,10)
        with self.assertRaises(live.DiagnosticStop):
            b.before(live.CHAT,"POST",None)
        with self.assertRaises(live.DiagnosticStop):
            b.before("https://api.giga.chat.evil.invalid/v1/chat/completions","POST",ssl.create_default_context())
        self.assertEqual(0,b.posts)

    def test_opt_in_proxy_mode_is_local_to_two_verified_diagnostic_hosts(self):
        b=live.Budget(2,2,100,10)
        visited=[]
        class Open:
            def open(self,request,timeout):
                visited.append(request.full_url)
                return _FakeResponse()
        with ExitStack() as st:
            st.enter_context(patch.object(socket.socket,"connect",side_effect=AssertionError("network denied")))
            opener=st.enter_context(patch.object(live,"build_opener",return_value=Open()))
            live.strict_transport(b,st,gc,direct_two_hosts=True)
            ctx=ssl.create_default_context()
            for url in (live.OAUTH,live.CHAT):
                gc.urlopen(Request(url,data=b'{"max_tokens":40}',method="POST"),timeout=1,context=ctx)
            for url in (live.CHAT+"?elsewhere=1","https://example.invalid"):
                with self.assertRaises(gc.GigaChatError):
                    gc.urlopen(Request(url,data=b'{}',method="POST"),timeout=1,context=ctx)
        self.assertEqual([live.OAUTH,live.CHAT],visited)
        self.assertEqual(2,opener.call_count)
        for args in opener.call_args_list:
            self.assertEqual({},args.args[0].proxies)
            self.assertIsInstance(args.args[-1],live.NoRedirect)

    def test_weather_only_launcher_reads_utf8_proof_before_starting(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            proof=base/"proof.json"
            out=base/"result.json"
            sha="fake-sha"
            proof.write_text(json.dumps({"requested_sha":sha,"chat_attempts":1,"real_chat_response_count":1,
                  "diagnostic_transport":"direct_two_hosts","records":[{"id":"diag","answer":"Проверка видимости."}]},
                  ensure_ascii=False),encoding="utf-8-sig")
            cli=["weather","--live","--expected-sha",sha,"--weather-dialogue","--limit","3",
                 "--diagnostic-report",str(proof),"--out",str(out),"--max-chat-calls","6","--max-http-posts","7",
                 "--max-output-tokens","864","--direct-two-hosts"]
            expected={"application_turns":3,"chat_attempts":3,"real_chat_response_count":3}
            with patch.object(sys,"argv",cli), patch.object(sys,"stdout",io.StringIO()), patch.object(live,"run",return_value=expected) as run:
                live.main()
            args,budget=run.call_args.args
            self.assertTrue(args.weather_dialogue)
            self.assertTrue(args.direct_two_hosts)
            self.assertEqual(6,budget.chat_limit)
            self.assertEqual(expected,json.loads(out.read_text(encoding="utf-8")))
            with patch.object(sys,"argv",cli[:-1]), patch.object(sys,"stderr",io.StringIO()), patch.object(live,"run") as run:
                with self.assertRaises(SystemExit):
                    live.main()
                run.assert_not_called()
