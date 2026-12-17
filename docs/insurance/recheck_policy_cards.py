"""Repeat the 21 saved policy-card checks; uses only the Python standard library."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import posixpath
import subprocess
import sys
import xml.etree.ElementTree as ET
from zipfile import ZipFile

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
      'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
PKG = '{http://schemas.openxmlformats.org/package/2006/relationships}'


def read_cases(path: Path):
    with ZipFile(path) as book:
        manifest = ET.fromstring(book.read('xl/workbook.xml'))
        sheet = next(s for s in manifest.findall('s:sheets/s:sheet', NS)
                     if s.attrib['name'] == 'Локальные тесты')
        rid = sheet.attrib['{' + NS['r'] + '}id']
        links = ET.fromstring(book.read('xl/_rels/workbook.xml.rels'))
        target = next(r.attrib['Target'] for r in links.findall(PKG + 'Relationship')
                      if r.attrib['Id'] == rid)
        target = target.lstrip('/') if target.startswith('/') else posixpath.normpath(posixpath.join('xl', target))
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            strings = [''.join(t.text or '' for t in s.findall('.//s:t', NS))
                       for s in ET.fromstring(book.read('xl/sharedStrings.xml')).findall('s:si', NS)]
        data = ET.fromstring(book.read(target))
        for row in data.findall('s:sheetData/s:row', NS):
            values = {}
            for cell in row.findall('s:c', NS):
                col = ''.join(c for c in cell.attrib['r'] if c.isalpha())
                kind = cell.attrib.get('t')
                raw = cell.findtext('s:v', default=None, namespaces=NS)
                if kind == 'inlineStr':
                    value = ''.join(t.text or '' for t in cell.findall('.//s:t', NS))
                elif raw is None:
                    value = None
                elif kind == 's':
                    value = strings[int(raw)]
                elif kind in ('str', 'e'):
                    value = raw
                else:
                    value = float(raw)
                values[col] = value if value != '' else None
            if values.get('A') and values['A'] != 'ID':
                yield values


def cell(value):
    return '—' if value is None else str(value).removesuffix('.0')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[2])
    parser.add_argument('--archive-sha', help='SHA из комментария GitHub ZIP, если нет .git')
    args = parser.parse_args()
    root = args.repo.resolve()
    if (root / '.git').exists():
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
        dirty = subprocess.check_output(['git', 'status', '--porcelain', '--', 'backend/product_rules.py', 'docs/insurance/policy-cards.xlsx'], cwd=root, text=True).strip()
        if dirty:
            parser.error('Код расчёта или карточки изменены относительно HEAD; проверьте чистую копию.')
    elif args.archive_sha and root.name.endswith(args.archive_sha):
        sha = args.archive_sha
    else:
        parser.error('Для архива укажите --archive-sha; имя папки должно оканчиваться на этот SHA.')
    card = root / 'docs/insurance/policy-cards.xlsx'
    source = root / 'backend/product_rules.py'
    sys.path.insert(0, str(root))
    from backend.product_rules import evaluate_product_claim
    cases = list(read_cases(card))
    if len(cases) != 21 or len({c['A'] for c in cases}) != 21:
        raise ValueError('Ожидались 21 уникальный пример из исходной карточки.')
    print(f'SHA: `{sha}`\n')
    print(f'- SHA-256 карточек: `{hashlib.sha256(card.read_bytes()).hexdigest()}`')
    print(f'- SHA-256 кода расчёта: `{hashlib.sha256(source.read_bytes()).hexdigest()}`\n')
    print('| ID | Минуты | Условие | Эталон: статус / сумма / валюта | Факт: статус / сумма / валюта | Недостающие поля (факт) | Итог |')
    print('|---|---:|---|---|---|---|---|')
    passed = 0
    for case in cases:
        data = json.loads(case['D'])
        expected = (case['E'], case.get('F'), case.get('I'))
        result = evaluate_product_claim(case['B'], data)
        actual = (result['status'], result['amount'], result['currency'])
        ok = expected == actual
        passed += ok
        condition = ('минуты не указаны' if data.get('delay_minutes') is None else
                     'нет подтверждения перевозчика' if data.get('carrier_proof') is False else
                     'территория не подходит' if data.get('territory_ok') is False else
                     'есть исключение' if data.get('exclusion_present') is True else
                     'лимит уже использован' if data.get('previous_payout_paid') is True else
                     'предыдущая выплата неизвестна' if data.get('previous_payout_paid') is None else
                     'территория неизвестна' if data.get('territory_ok') is None else
                     'остальные входы по эталону')
        print('| ' + ' | '.join([case['A'], cell(data.get('delay_minutes')), condition,
            ' / '.join(map(cell, expected)), ' / '.join(map(cell, actual)),
            ', '.join(result['missing_fields']) or '—', 'PASS' if ok else 'FAIL']) + ' |')
    print(f'\nИтого: **{passed}/{len(cases)} PASS**, {len(cases)-passed} FAIL.')
    return 0 if passed == len(cases) else 1


if __name__ == '__main__':
    raise SystemExit(main())
