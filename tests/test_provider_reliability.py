"""Simulated failures at the HTTPS boundary, without provider keys or calls."""
import io
import json
import ssl
import unittest
from contextlib import ExitStack
from datetime import date, timedelta
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

from backend import gigachat_client as gc, rasp
from backend.provider_retry import RequestBudget
from tests.test_connections import sample


def failure(code, after=None):
    return HTTPError("https://example.invalid", code, "", {"Retry-After": after} if after else {}, io.BytesIO())


class ProviderReliability(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch("backend.provider_retry.time.sleep"))
        rasp._settlement.cache_clear()
        self.addCleanup(rasp._settlement.cache_clear)

    def test_transient_single_replay_and_correct_timeout(self):
        budget = RequestBudget(2)
        send = Mock(side_effect=[failure(503),42,failure(502)])
        self.assertEqual(budget.send(send,timeout=10),42)
        with self.assertRaises(HTTPError): budget.send(send,timeout=10)
        self.assertEqual(send.call_count,3)
        for args in send.call_args_list:
            self.assertTrue(0 < args.args[0] <= 2)

    def test_no_retry_nontransient_or_explicit_backoff(self):
        for exc in (failure(401), failure(403), failure(429), failure(503,"20"), URLError(ssl.SSLCertVerificationError())):
            with self.subTest(exc=exc):
                send=Mock(side_effect=exc)
                with self.assertRaises(OSError): RequestBudget(2).send(send,timeout=1)
                send.assert_called_once()
        dead=Mock()
        with self.assertRaises(TimeoutError): RequestBudget(0).send(dead,timeout=1)
        dead.assert_not_called()

    def schedule(self, outputs):
        day = date.today() + timedelta(days=2)
        mixed=sample(day); direct=mixed["details"][0]
        events = []
        def read(request, timeout):
            parts=urlsplit(request.full_url); q=parse_qs(parts.query); path=parts.path
            if 'nearest_settlement' in path:
                events.append('city')
                return io.BytesIO(json.dumps({"type":"settlement","code":"c"+q["lat"][0]}).encode())
            events.append(q["transfers"][0])
            data = next(outputs)
            if isinstance(data,BaseException): raise data
            return io.BytesIO(json.dumps({"segments":[direct,mixed] if data == 'mixed' else [direct]}).encode())
        opener=Mock(); opener.open.side_effect=read
        with patch.object(rasp,"build_opener",return_value=opener), patch.object(rasp,"setting",return_value="fixture"), rasp.search_window():
            result=rasp.search_itineraries({"latitude":1,"longitude":3},{"latitude":2,"longitude":4},day)
        return events,result

    def test_retry_same_mixed_query_then_get_both_types(self):
        events,(flights,connections,complete)=self.schedule(iter([failure(502),'mixed']))
        self.assertEqual((len(flights),len(connections),complete), (1,1,True))
        self.assertEqual(events,['city','city','true','true'])

    def test_repeated_outage_keeps_direct_only_without_requerying_city(self):
        events,(flights,connections,complete)=self.schedule(iter([failure(503),failure(503),'direct']))
        self.assertEqual((len(flights),connections,complete), (1,[],False))
        self.assertEqual(events,['city','city','true','true','false'])

    def test_settlement_errors_not_empty_or_cached(self):
        place={"latitude":1,"longitude":3}
        for data in ({}, {"error":{}}, {"type":"settlement"}, {"type":"settlement","code":[]}, {"type":"station","code":"s123"}):
            with patch.object(rasp,"request_json",return_value=data) as source:
                with self.assertRaises(rasp.SettlementUnavailable):
                    rasp.search_itineraries(place, place, date.today())
                source.assert_called_once()
        with patch.object(rasp,"request_json",side_effect=failure(404)):
            with self.assertRaises(rasp.SettlementNotFound): rasp.city_code(place)
        with patch.object(rasp,"request_json",return_value={"type":"settlement","code":"c123"}):
            self.assertEqual(rasp.city_code(place), "c123")

    def test_gigachat_real_transport_boundary_one_replay_never_logs_credentials(self):
        def answer():
            return gc.request_json(gc.CHAT_URL, b"{}", {"Authorization":"Bearer fixture"})
        raw=io.BytesIO(b'{"choices":[]}')
        with patch.object(gc, "urlopen",side_effect=[failure(502),raw,failure(503)]) as upstream, patch.object(gc,"setting",return_value=""):
            @gc.bounded_model_turn
            def turn():
                self.assertEqual(answer(), {"choices":[]})
                with self.assertRaises(gc.GigaChatError): answer()
            with self.assertLogs(gc.__name__,level="WARNING") as logs:
                turn()
            self.assertEqual(upstream.call_count,3)
            self.assertIn("status=503", str(logs.output))
            self.assertNotIn("Bearer", str(logs.output))
