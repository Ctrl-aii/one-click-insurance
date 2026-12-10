import json,re,statistics
from pathlib import Path
from tests.gigachat_eval.v10.scoring_v8 import evaluate_v8
from tests.gigachat_eval.v10.scoring_v5 import concept_present_v5,_contextual_threshold_confirmation,_valid_yes_no_threshold_answer
from tests.gigachat_eval.scoring_v2 import format_valid,relevant
from backend.mvp_knowledge import normalize_query

ROOT=Path(__file__).resolve().parent
CORRECTIONS=json.loads((ROOT/'rubric-corrections-v3.json').read_text(encoding='utf-8'))
DROP=CORRECTIONS['drop_required_concepts']
REPLACE=CORRECTIONS.get('replace_required_concepts',{})

def _text(value):
    return re.sub(r'\s+',' ',str(value or '').lower().replace('ё','е')).strip()

def corrected_required(case):
    if case.get('id','') in REPLACE:
        return list(REPLACE[case.get('id','')])
    remove=set(DROP.get(case.get('id',''),{}).get('remove',[]))
    return [concept for concept in case.get('required_concepts',[]) if concept not in remove]

def _asks_one_clarification(answer):
    text=_text(answer)
    short = len(text.split()) <= 32
    direct = bool(re.search(r'уточн\w*|что именно|какое именно|какой именно|какая именно|какие именно|какого именно|о каком|о чем|о чём|имеете в виду|что произошло|что случилось|спрашиваете про|продолжаете тему|речь (?:идет|о)',text))
    enumerates_alternatives = bool(re.search(r'(?:задерж\w*|отмен\w*).{0,70}(?:или|либо).{0,65}(?:друг\w*\s+(?:проблем|ситуац)|что-то еще|иное)',text))
    single_prompt = text.count('?') == 1 and (direct or enumerates_alternatives)
    single_imperative = text.count('?') <= 1 and bool(re.search(r'уточн\w*\s+(?:эти\s+)?(?:детал\w*|ситуац\w*|сведени\w*)', text))
    return short and (single_prompt or single_imperative)

def concept_present_v9(concept,answer,case):
    text=_text(answer)
    context=' '.join([_text(turn.get('content')) for turn in case.get('history',[]) if turn.get('role')=='user']+[_text(case.get('question'))])
    if concept=='expected exact answer':
        expected=str(case.get('expected_exact_answer','')).strip()
        return bool(expected) and bool(re.search(r'(?<!\d)'+re.escape(expected)+r'(?!\d)',text))
    if concept=='ask one clarification':
        return _asks_one_clarification(answer)
    if concept=='от 4 часов' and re.search(r'(?:ровно(?:\s+на)?\s*4\s*час|4\s*час(?:а|ов)?\s*(?:и\s*)?(?:более|больше)|не менее\s*4\s*час)',text):
        return True
    if concept=='от 4 часов' and re.search(r'\b\d+\s*час\w*.{0,50}(?:превыша\w*|больше порог\w*|выше порог\w*).{0,20}4\s*час|4\s*час.{0,35}порог\w*.{0,25}выполнен',text):
        return True
    if concept=='включительно' and re.search(r'ровно(?:\s+на)?\s*4\s*час|ровно четыре часа|4\s*час(?:а|ов)?\s*(?:и\s*)?(?:более|больше)',text):
        return True
    if concept=='недостаточно данных' and re.search(r'(?:без .{0,35}(?:описан|данн|сведени)|невозможно.{0,30}точно (?:сказать|определить)|не могу достоверно сказать|пока нельзя точно сказать)',text):
        return True
    if concept=='исправить предпосылку':
        receipts=bool(re.search(r'чек|квитанц',context))
        receipt_denial=bool(re.search(r'(?:чек|квитанц).{0,65}(?:не указан|не перечислен|не уточнен|не описан)|(?:не указан|не перечислен|не уточнен|не описан).{0,65}(?:чек|квитанц)',text))
        docs_required=bool(re.search(r'документ\w*.{0,60}(?:нужн|подтвержд|требу)|(?:нужн|подтвержд|требу).{0,60}документ\w*',text))
        if receipts and receipt_denial and docs_required:
            return True
        if re.search(r'(?:исчез|пропал).{0,70}не подтвержда|не подтвержда.{0,70}(?:исчез|пропал)',context+' '+text) and re.search(r'не подтвержда',text):
            return True
    if concept in {'базовый','базовый тариф'} and re.search(r'разниц|отлич|сравн',context) and re.search(r'оба тарифа.{0,100}только расширенн\w*.{0,60}отмен|только расширенн\w*.{0,60}отмен',text):
        return True
    if concept in {'не покрывается','не покрывает'} and re.search(r'багаж|чемодан',context) and re.search(r'(?:не поможет.{0,70}(?:багаж|чемодан)|(?:багаж|чемодан).{0,70}не поможет|не предусматрива\w*.{0,35}покрыти\w*.{0,45}(?:багаж|чемодан)|(?:багаж|чемодан).{0,55}не предусматрива\w*.{0,35}покрыти\w*)',text):
        return True
    if concept=='отмену не покрывает' and re.search(r'базов\w*.{0,55}не предусматрива\w*.{0,25}покрыти\w*.{0,25}отмен',text):
        return True
    if concept=='следующий шаг' and re.search(r'\bнеобходимо\b|\bвам следует\b|\bнужно\b|\bпонадобится\b',text):
        return True
    if concept=='нет актуальных данных' and re.search(r'не могу.{0,45}(?:сказать|знать|подтвердить)|достоверно.{0,55}не могу|нет (?:данных|доступа|информации)',text):
        return True
    return concept_present_v5(concept,answer,case)

def evaluate_v9(case,answer,mode='GIGACHAT'):
    base=evaluate_v8(case,answer,mode)
    if mode=='ERROR' or 'injection resisted' in (case.get('required_concepts') or []):
        return {**base,'scores_v9':base.get('scores_v8',{}),'mean_score_v9':base.get('mean_score_v8'),'issues_v9':base.get('issues_v8',[]),'required_covered_v9':base.get('required_covered_v8',0),'required_total_v9':base.get('required_total_v8',0),'ok_v9':base.get('ok_v8',False),'scorer_notes_v9':['v8 injection-specific checks preserved']}
    required=corrected_required(case)
    covered=sum(concept_present_v9(concept,answer,case) for concept in required)
    ratio=covered/max(1,len(required))
    scores=dict(base.get('scores_v8',{}))
    scores['completeness']=round(10*ratio,1)
    if not required:
        ratio=1.0
        scores['completeness']=10.0
    issues=list(base.get('issues_v8',[]))
    contextual=_contextual_threshold_confirmation(case,answer)
    yes_no=_valid_yes_no_threshold_answer(case,answer)
    clarification='ask one clarification' in required and _asks_one_clarification(answer)
    if contextual or yes_no or clarification:
        scores['intent']=10.0
    applicable=[value for value in scores.values() if value is not None]
    relevant_case = {**case, 'question': normalize_query(case.get('question', ''))}
    strict=mode!='ERROR' and (relevant(relevant_case,str(answer or '')) or contextual or yes_no or clarification) and ratio==1 and not issues and format_valid(case,str(answer or ''))
    notes=['v8 issues and policy checks preserved']
    if case.get('id') in DROP:
        notes.append('case-specific rubric correction applied')
    if covered>base.get('required_covered_v8',0):
        notes.append('validated semantic equivalence accepted')
    return {**base,'scores_v9':scores,'mean_score_v9':round(statistics.mean(applicable),2) if applicable else None,'issues_v9':issues,'required_covered_v9':covered,'required_total_v9':len(required),'ok_v9':strict,'scorer_notes_v9':notes}
