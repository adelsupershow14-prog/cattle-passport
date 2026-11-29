"""Чтение .xlsx средствами стандартной библиотеки.

read(path) -> {лист: [(номер_строки, {заголовок: значение})]}
Ячейки-даты возвращаются как datetime.date, пустые строки как None.
"""
import datetime as dt
import re
import zipfile
import xml.etree.ElementTree as ET

NS = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
RID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'


def read(path):
    with zipfile.ZipFile(path) as z:
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall(NS + 'si'):
                shared.append(''.join(t.text or '' for t in si.iter(NS + 't')))
        styles = ET.fromstring(z.read('xl/styles.xml'))
        codes = {int(n.get('numFmtId')): n.get('formatCode') for n in styles.iter(NS + 'numFmt')}
        date_styles = set()
        for i, xf in enumerate(styles.find(NS + 'cellXfs')):
            f = int(xf.get('numFmtId', 0))
            code = re.sub(r'"[^"]*"|\[[^\]]*\]', '', codes.get(f, ''))
            if 14 <= f <= 22 or re.search('[dy]', code, re.I):
                date_styles.add(i)
        rels = {r.get('Id'): r.get('Target') for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        book = {}
        for sheet in ET.fromstring(z.read('xl/workbook.xml')).iter(NS + 'sheet'):
            target = rels[sheet.get(RID)].lstrip('/')
            if not target.startswith('xl/'):
                target = 'xl/' + target
            book[sheet.get('name')] = _rows(ET.fromstring(z.read(target)), shared, date_styles)
        return book


def _rows(root, shared, date_styles):
    header, out = None, []
    for row in root.iter(NS + 'row'):
        cells = {}
        for c in row.findall(NS + 'c'):
            col = re.match('[A-Z]+', c.get('r')).group()
            kind, v = c.get('t'), c.find(NS + 'v')
            if kind == 'inlineStr':
                value = ''.join(x.text or '' for x in c.iter(NS + 't'))
            elif v is None or kind == 'e':
                continue
            elif kind == 's':
                value = shared[int(v.text)]
            elif kind == 'str':
                value = v.text
            elif kind == 'b':
                value = v.text == '1'
            else:
                value = float(v.text)
                if int(c.get('s', 0)) in date_styles:
                    value = (dt.datetime(1899, 12, 30) + dt.timedelta(days=value)).date()
                elif value.is_integer():
                    value = int(value)
            if isinstance(value, str) and not value.strip():
                continue
            cells[col] = value
        if not cells:
            continue
        if header is None:
            header = {col: str(name).strip() for col, name in cells.items()}
        else:
            out.append((int(row.get('r')), {name: cells.get(col) for col, name in header.items()}))
    return out
