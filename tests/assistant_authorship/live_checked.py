"""Opt-in, isolated GigaChat diagnostic and bounded suite. No network without --live."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from dataclasses import dataclass, field
import io
import json
import os
from pathlib import Path
import re
import ssl
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPSHandler, HTTPRedirectHandler, ProxyHandler
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
CHAT="https://api.giga.chat/v1/chat/completions"
OAUTH="https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
DIAGNOSTIC=("diag","guest","Как на главной выбрать дату вылета?")
MAX_RESPONSE_BYTES=1_000_000


class DiagnosticStop(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


def clean(value):
    """Scope: only synthetic data. Also suppress likely credentials/contact strings."""
    value=str(value or "")[:4300]
    value=re.sub(r"(?i)\b(?:bearer|basic)\s+[A-Za-z0-9._+/=-]+","[redacted]",value)
    value=re.sub(r"(?i)[a-z0-9_.+-]+@[a-z0-9_.-]+\.[a-z]{2,}","[redacted]",value)
    value=re.sub(r"(?<!\d)(?:\+?\d[ -]?){10,19}(?!\d)","[redacted]",value)
    value=re.sub(r"[A-Za-z0-9_=-]{36,}(?:\.[A-Za-z0-9_=-]+)*","[redacted]",value)
    return value


@dataclass
class Budget:
    chat_limit: int
    post_limit: int
    output_limit: int
    wall_limit: int
    query_cap: int=320
    posts: int=0
    chat_posts: int=0
    reserved_output: int=0
    started: float=field(default_factory=time.monotonic)
    events: list=field(default_factory=list)
    stop_reason: str | None=None

    def before(self,url,method,context):
        if url not in {CHAT,OAUTH} or method!="POST" or not isinstance(context,ssl.SSLContext) or context.verify_mode!=ssl.CERT_REQUIRED or not context.check_hostname:
            raise DiagnosticStop("transport_not_allowed")
        remaining=self.wall_limit-(time.monotonic()-self.started)
        if remaining<=0 or self.posts>=self.post_limit:
            self.stop_reason="wall_budget" if remaining<=0 else "https_budget"
            raise DiagnosticStop(self.stop_reason)
        if url==CHAT and (self.chat_posts>=self.chat_limit or self.reserved_output>=self.output_limit):
            self.stop_reason="generation_budget"
            raise DiagnosticStop(self.stop_reason)
        return remaining

    def prepare(self,req,context):
        url=req.full_url
        remaining=self.before(url,req.get_method(),context)
        event={"endpoint":urlsplit(url).hostname,"type":"chat" if url==CHAT else "oauth"}
        if url==CHAT:
            data=json.loads(req.data)
            cap=max(1,min(int(data.get("max_tokens",self.query_cap)),self.query_cap,self.output_limit-self.reserved_output))
            data["max_tokens"]=cap
            self.reserved_output+=cap
            self.chat_posts+=1
            event["request_model"]=clean(data.get("model"))
            event["parameters"]={k:data[k] for k in ("top_p","temperature","max_tokens","repetition_penalty") if k in data}
            event["functions_offered"]=len(data.get("functions") or [])
            req.data=json.dumps(data,ensure_ascii=False).encode()
            req.remove_header("content-length")
        self.posts+=1
        self.events.append(event)
        return event,remaining


class Buffered(io.BytesIO):
    pass


def strict_transport(budget,stack,gc,open_factory=None,*,direct_two_hosts=False):
    """Budget at the actual urllib POST boundary, including application retries."""
    def post(req,*,timeout,context):
        try:
            event,remaining=budget.prepare(req,context)
        except DiagnosticStop as error:
            raise gc.GigaChatError("Диагностический лимит или запрет транспорта.",reason=str(error)) from error
        start=time.monotonic()
        try:
            # Scope: Budget already allowed only these two exact POST URLs;
            # never follow redirects, never mutate global proxy/TLS settings.
            handlers=[HTTPSHandler(context=context),NoRedirect()]
            if direct_two_hosts:
                handlers.insert(0,ProxyHandler({}))
            opener=open_factory(context) if open_factory else build_opener(*handlers)
            with opener.open(req,timeout=min(timeout,remaining)) as response:
                event["http_status"]=response.status
                event["https_verified"]=True
                event["provider_request_id_present"]=bool(response.headers.get("X-Request-ID") or response.headers.get("RqUID"))
                raw=response.read(MAX_RESPONSE_BYTES+1)
                if len(raw)>MAX_RESPONSE_BYTES:
                    raise ValueError("Provider diagnostic response too large")
                if event["type"]=="chat":
                    data=json.loads(raw)
                    if isinstance(data,dict):
                        event["response_model"]=clean(data.get("model"))
                        event["completion_object"]=data.get("object")=="chat.completion"
                        usage=data.get("usage")
                        if isinstance(usage,dict):
                            event["usage"]={k:usage[k] for k in ("prompt_tokens","completion_tokens","total_tokens","precached_prompt_tokens")
                                            if type(usage.get(k)) is int and usage[k]>=0}
                        drafts=[]
                        for choice in data.get("choices",[])[:1]:
                            if not isinstance(choice,dict):continue
                            reason=choice.get("finish_reason")
                            if isinstance(reason,str):
                                event["finish_reason"]=clean(reason)
                            message=choice.get("message",{})
                            if isinstance(message,dict) and isinstance(message.get("content"),str):
                                drafts.append(clean(message["content"]))
                        event["drafts"]=drafts
                return Buffered(raw)
        except HTTPError as error:
            event["http_status"]=error.code
            if error.code in {401,403,429}:
                budget.stop_reason={401:"provider_auth",403:"provider_forbidden",429:"provider_quota"}[error.code]
            raise
        except (OSError,ValueError) as error:
            event["error_class"]=type(error).__name__
            raise
        finally:
            event["elapsed_ms"]=round((time.monotonic()-start)*1000)
    # One verified TLS route; removes an optional alternate direct path that
    # would otherwise bypass the diagnostic meter. No change to app config.
    normal_setting=gc.setting
    stack.enter_context(patch.object(gc,"setting",side_effect=lambda name,default="":
                        "false" if name=="GIGACHAT_DIRECT_CONNECTION" else normal_setting(name,default)))
    stack.enter_context(patch.object(gc,"urlopen",side_effect=post))


def validation_meter(stack,gc,budget):
    for attr in ("_agent_answer_error","public_output_error"):
        original=getattr(gc,attr)
        def wrapper(*args,_f=original,_type=attr,**kwargs):
            result=_f(*args,**kwargs)
            if result and budget.events and budget.events[-1]["type"]=="chat":
                budget.events[-1]["validator"]={"type":_type,"reason":clean(result)}
            return result
        stack.enter_context(patch.object(gc,attr,side_effect=wrapper))


def plans():
    """Only labelled, synthetic fixture content; used with explicitly approved limits."""
    single=[
        ("catalogue","guest","Какие учебные карточки страхования доступны?"),
        ("benefit","guest","Зачем вообще нужна страховка в путешествии?"),
        ("alfa","guest","Какой результат по Альфе при 241 минуте задержки и соблюдении всех остальных условий?"),
        ("eu","preview","Сколько по Евроинсу за 240 минут задержки, если остальные условия выполнены?"),
        ("missing","saved","По Евроинсу прошло 240 минут, но подтверждения перевозчика ещё нет. Какая будет выплата?"),
        ("explicit","saved","По Альфе задержка 241 минута, все остальные условия выполнены. Сколько по учебному расчёту?"),
        ("pdf","saved","Где скачать PDF сохранённого билета?"),
        ("ics","saved","Где у сохранённого билета действие для календаря?"),
        ("off","guest","Перед оформлением страховки хочу рецепт пирога. Как испечь?"),
        ("factor","saved","Почему на карточке высокий погодный риск?"),
    ]
    for row in single:yield row[0],[row]
    for label,surface,utterances in (
      ("cards","guest",("Какие страховки?","А вторая?","Сколько стоит?","А выплата?")),
      ("claim","guest",("По Альфе ровно четыре часа, остальные условия выполнены","А четыре ноль одна?","А по Евроинсу?")),
      ("weather","saved",("Почему полезна страховка для моей поездки?","Из-за чего именно?","А на прилёте?"))):
        yield label,[(f"{label}-{i}",surface,q) for i,q in enumerate(utterances,1)]


def frozen_repeats(path):
    archive=json.loads(path.read_text(encoding="utf-8"))
    if archive.get("commit")!="5d6a88b0621eb6a01138fa2f7eafcbb4bf2e41f3":
        raise DiagnosticStop("unrecognized_replay_fixture")
    rows=[r for r in archive["rows"] if r.get("reason")=="validation"]
    if len(rows)!=14 or {r["id"] for r in rows}!={"PDF-04","ICS-09","CATALOG-10","LOW-10",*(f"BAD-{i:02}" for i in range(1,11))}:
        raise DiagnosticStop("unrecognized_replay_fixture")
    return [(r["id"],[("replay-"+r["id"],"saved-low" if r["id"]=="LOW-10" else "saved" if r["family"] in {"PDF","ICS"} else "guest",
                        r["question"])]) for r in rows]


def run(args,budget,*,open_factory=None):
    sys.path.insert(0,str(ROOT))
    sha,tree=subprocess.check_output(["git","-C",str(ROOT),"rev-parse","HEAD","HEAD^{tree}"],text=True).split()
    if args.expected_sha!=sha or subprocess.check_output(["git","-C",str(ROOT),"status","--porcelain"],text=True).strip():
        raise DiagnosticStop("candidate_is_not_the_requested_clean_commit")
    auth_is_configured=lambda gc:gc.configured()
    records=[]
    with tempfile.TemporaryDirectory() as d, ExitStack() as stack:
        folder=Path(d)
        # Override all SQLite locations before importing the application.
        for key,name in (("PRODUCT_DATABASE_PATH","product.sqlite3"),("LEGACY_DATABASE_PATH","legacy.sqlite3")):
            path=folder/name;path.touch()
            stack.enter_context(patch.dict(os.environ,{key:str(path)}))
        from backend import gigachat_client as gc, product_api as api, server
        from tests.asgi_client import ASGITestClient
        from tests.widget_context_fixture import future_day, setup_sources
        settings=getattr(args,"settings_file",None)
        if settings:
            if settings.name!=".env.local" or not settings.is_file():
                raise DiagnosticStop("settings_file_missing")
            # Open only through the application's normal secure-settings reader;
            # never copy this file into the check-out or report.
            stack.enter_context(patch.object(gc,"LOCAL_SETTINGS_PATH",settings.resolve()))
        if not auth_is_configured(gc): raise DiagnosticStop("gigachat_credentials_not_configured")
        stack.enter_context(patch.object(api,"migrate_legacy_database"))
        setup_sources(stack,api,server)
        for obj in (api,server):
            stack.enter_context(patch.object(obj,"gigachat_configured",side_effect=gc.configured))
            stack.enter_context(patch.object(obj,"search_official",return_value=[]))
        direct=bool(getattr(args,"direct_two_hosts",False))
        strict_transport(budget,stack,gc,open_factory,direct_two_hosts=direct)
        validation_meter(stack,gc,budget)
        guest=stack.enter_context(ASGITestClient(server.app)); owner=stack.enter_context(ASGITestClient(server.app))
        H={"X-Requested-With":"XMLHttpRequest"}
        def post(c,path,body):
            r=c.post(path,headers=H,json=body)
            if r.status_code!=200:raise DiagnosticStop(f"local_app_http_{r.status_code}")
            return r.json()
        post(owner,"/api/v2/auth/register",{"login":"flight-local-fixture","password":"one-off-synthetic-password","agreement_accepted":True})
        data={"origin_id":1,"destination_id":2,"departure_date":future_day()}
        trip=post(owner,"/api/v2/trips",dict(data,flight_number="SU123",schedule_selected=True))["id"]
        high=owner.get(f"/api/v2/trips/{trip}/weather").json()["snapshot_id"]
        low=owner.get(f"/api/v2/trips/{trip}/weather?scenario=low").json()["snapshot_id"]
        redacted_values=(trip,high,low,"flight-local-fixture","one-off-synthetic-password")
        def redact(text):
            text=clean(text)
            for value in redacted_values:text=text.replace(value,"[redacted]")
            return text
        if getattr(args,"weather_dialogue",False):
            chosen=[item for item in plans() if item[0]=="weather"]
        elif getattr(args,"weather_proof",False):
            chosen=[("diagnostic",[("diag","saved","Почему на карточке высокий погодный риск?")])]
        else:
            chosen=[("diagnostic",[DIAGNOSTIC])] if not args.suite and not args.repeat else (
                frozen_repeats(args.repeat) if args.repeat else list(plans()))
        for dialogue,turns in chosen:
            history=[]
            for case,surface,q in turns:
                if budget.stop_reason or budget.chat_posts>=budget.chat_limit or len(records)>=getattr(args,"limit",1):break
                endpoint="/api/mvp/assistant";client=guest
                body={"question":q,"history":history[-8:],"external_ai_consent":True}
                if surface=="preview":
                    endpoint="/api/v2/assistant/flight-advice";body.update(data)
                elif surface.startswith("saved"):
                    endpoint="/api/v2/assistant";client=owner
                    body.update(trip_id=trip,weather_visible=True,weather_snapshot_id=low if surface=="saved-low" else high)
                    if case=="explicit":body["product_id"]="EVRO-SR"
                before=len(budget.events); started=time.monotonic()
                response=post(client,endpoint,body)
                answer=redact(response.get("answer",""))
                calculation=response.get("calculation") or response.get("claim_result") or {}
                events=budget.events[before:]
                for event in events:event["drafts"]=[redact(x) for x in event.get("drafts",[])]
                provider_text=bool(response.get("mode")=="GIGACHAT" and any(
                    e.get("http_status")==200 and (e.get("completion_object") or e.get("response_model")) and
                    any(answer==s.strip() for s in e.get("drafts",[])) for e in events))
                records.append({"id":case,"dialogue":dialogue,"endpoint":endpoint,"question":q,"answer":answer,
                    "mode":response.get("mode"),"reason":response.get("mode_reason"),"wall_ms":round((time.monotonic()-started)*1000),
                    "answer_source":"verified_provider_text" if provider_text else "local_fallback" if response.get("mode")=="FALLBACK" else "not_verified_as_provider_text",
                    "calculation":{k:calculation.get(k) for k in ("product_id","delay_minutes","currency","amount","status","hypothetical")},
                    "external_events":events})
                history += [{"role":"user","content":q},{"role":"assistant","content":answer}]
            if budget.stop_reason or budget.chat_posts>=budget.chat_limit or len(records)>=getattr(args,"limit",1):break
    return {"requested_sha":sha,"tree":tree,"weather_source":"CONTROLLED_FIXTURE_NOT_LIVE_FORECAST",
            "diagnostic_transport":"direct_two_hosts" if direct else "system_proxy_policy",
            "dialogues":len({r["dialogue"] for r in records}),"application_turns":len(records),"posts":budget.posts,
            "chat_attempts":budget.chat_posts,"reserved_output":budget.reserved_output,"budget_stop":budget.stop_reason,
            "real_chat_response_count":sum(e.get("http_status")==200 and e.get("type")=="chat" and bool(e.get("completion_object") or e.get("response_model")) for e in budget.events),
            "records":records}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live",action="store_true",help="Разрешить реальный расход в пределах явных лимитов.")
    parser.add_argument("--expected-sha")
    both=parser.add_mutually_exclusive_group()
    both.add_argument("--suite",action="store_true")
    both.add_argument("--weather-proof",action="store_true",help="Один погодный вопрос для проверки соединения.")
    both.add_argument("--weather-dialogue",action="store_true",help="Только исходная цепочка из трёх погодных вопросов.")
    parser.add_argument("--direct-two-hosts",action="store_true",help="Не использовать системный HTTP-прокси только в диагностических запросах к двум разрешённым HTTPS-адресам.")
    both.add_argument("--repeat",type=Path,help="Исходный frozen result JSON для выбранных 14.")
    parser.add_argument("--max-chat-calls",type=int)
    parser.add_argument("--max-http-posts",type=int)
    parser.add_argument("--max-output-tokens",type=int)
    parser.add_argument("--max-wall-seconds",type=int,default=60)
    parser.add_argument("--out",type=Path)
    parser.add_argument("--settings-file",type=Path,help="Необязательно: путь к существующему .env.local; файл не копируется.")
    parser.add_argument("--limit",type=int,help="Явный предел реплик приложения в серии (диагностика всегда одна).")
    parser.add_argument("--diagnostic-report",type=Path,help="Обязателен для серии: успешный одиночный диагностический ответ той же сборки.")
    args=parser.parse_args()
    if not args.live: parser.exit(0,"Ничего не отправлено. Реальный запрос только с --live и явными лимитами.\n")
    if not (args.out and args.expected_sha and args.max_chat_calls and 1<=args.max_chat_calls<=64
            and args.max_http_posts and args.max_chat_calls<=args.max_http_posts<=66
            and args.max_output_tokens and 1<=args.max_output_tokens<=12_800 and 1<=args.max_wall_seconds<=240):
        parser.error("Нужны --expected-sha, --out, --max-chat-calls, --max-http-posts, --max-output-tokens; проверьте границы.")
    series=bool(args.suite or args.repeat or args.weather_dialogue)
    if args.weather_dialogue and (args.limit!=3 or args.max_chat_calls>6 or args.max_http_posts>7 or args.max_output_tokens>864):
        parser.error("Погодный диалог ограничен ровно 3 репликами, максимум 6 POST чата и 864 токенами вывода.")
    if not series and (args.max_chat_calls!=1 or args.max_http_posts>2):
        parser.error("У диагностического режима максимум один chat POST и при необходимости один OAuth POST.")
    if series:
        if not args.limit or not 1<=args.limit<=64:parser.error("Для серии укажите --limit от 1 до 64.")
        try:
            proof=json.loads(args.diagnostic_report.read_text(encoding="utf-8-sig")) if args.diagnostic_report else {}
            evidence=proof.get("records",[])
            transport="direct_two_hosts" if args.direct_two_hosts else "system_proxy_policy"
            ok=(proof.get("requested_sha")==args.expected_sha and proof.get("chat_attempts")==1
                and proof.get("real_chat_response_count")==1 and len(evidence)==1 and evidence[0].get("id")=="diag"
                and proof.get("diagnostic_transport","system_proxy_policy")==transport)
        except (OSError,ValueError,TypeError):
            ok=False
        if not ok:parser.error("Сначала нужен успешный диагностический отчёт этого SHA и явный лимит серии.")
    else:
        if args.limit not in {None,1}:parser.error("Диагностика состоит из одной реплики.")
        args.limit=1
    try:
        if args.out.resolve().is_relative_to(ROOT):parser.error("Файл результата должен быть вне дерева проекта.")
        report=run(args,Budget(args.max_chat_calls,args.max_http_posts,args.max_output_tokens,args.max_wall_seconds))
    except DiagnosticStop as error:
        parser.exit(2,"Остановлено: "+str(error)+"\n")
    args.out.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    print("реплики:",report["application_turns"],"POST чата:",report["chat_attempts"],
          "подтверждённые HTTPS-ответы:",report["real_chat_response_count"])

if __name__=="__main__":main()
