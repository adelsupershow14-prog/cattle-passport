"""Небольшая книга для показа «предпросмотр → применить → откатить».

    python scripts/make_demo_file.py passport.db demo_import.xlsx

Книга содержит все листы, но только несколько ВЫМЫШЛЕННЫХ строк про животных из базы:
три контрольные дойки, строку ветжурнала только с кличкой (уйдёт в карантин)
и строку с неизвестным номером.
"""
import sqlite3
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from passport import importer  # noqa: E402

DATE = '2026-11-20'


def column(i):
    return (column(i // 26 - 1) if i >= 26 else '') + chr(65 + i % 26)


def write_xlsx(path, sheets):
    """sheets: {лист: [строка заголовков, строки данных...]}"""
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    pkg = 'http://schemas.openxmlformats.org/package/2006'
    kind = 'application/vnd.openxmlformats-officedocument.spreadsheetml'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        entries, rels, types = [], [], []
        for n, (name, rows) in enumerate(sheets.items(), 1):
            xml = []
            for r, row in enumerate(rows, 1):
                cells = []
                for c, value in enumerate(row):
                    if value is None:
                        continue
                    ref = f'{column(c)}{r}'
                    if isinstance(value, (int, float)):
                        cells.append(f'<c r="{ref}"><v>{value}</v></c>')
                    else:
                        cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
                xml.append(f'<row r="{r}">{"".join(cells)}</row>')
            z.writestr(f'xl/worksheets/sheet{n}.xml', f'<worksheet xmlns="{ns}"><sheetData>{"".join(xml)}</sheetData></worksheet>')
            entries.append(f'<sheet name="{escape(name)}" sheetId="{n}" r:id="rId{n}"/>')
            rels.append(f'<Relationship Id="rId{n}" Type="{rel}/worksheet" Target="worksheets/sheet{n}.xml"/>')
            types.append(f'<Override PartName="/xl/worksheets/sheet{n}.xml" ContentType="{kind}.worksheet+xml"/>')
        z.writestr('xl/workbook.xml', f'<workbook xmlns="{ns}" xmlns:r="{rel}"><sheets>{"".join(entries)}</sheets></workbook>')
        rels.append(f'<Relationship Id="rIdS" Type="{rel}/styles" Target="styles.xml"/>')
        z.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="{pkg}/relationships">{"".join(rels)}</Relationships>')
        z.writestr('xl/styles.xml', f'<styleSheet xmlns="{ns}"><cellXfs count="1"><xf numFmtId="0"/></cellXfs></styleSheet>')
        z.writestr('_rels/.rels', f'<Relationships xmlns="{pkg}/relationships"><Relationship Id="rId1" Type="{rel}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr('[Content_Types].xml', f'<Types xmlns="{pkg}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="{kind}.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="{kind}.styles+xml"/>{"".join(types)}</Types>')


def demo(con):
    sheets = {name: [columns] for name, columns in importer.SHEETS.items()}
    cows = con.execute("""SELECT p.inv, p.name FROM v_passport p WHERE p.status = 'в стаде' AND p.sex = 'F'
        AND p.record_state = 'active' AND p.last_calving < ? AND p.name IS NOT NULL
        AND p.current_group IN ('Раздой','Дойное 1','Дойное 2')
        ORDER BY CAST(p.inv AS INTEGER) LIMIT 3""", (DATE,)).fetchall()
    if not cows:
        raise SystemExit('В базе нет дойных коров: сначала загрузите основной файл')
    for k, (inv, _) in enumerate(cows):
        sheets['Контрольные дойки'].append([int(inv), DATE, f'{27 + k},4', 3.8, 3.2, 150 + k, 100])
    sheets['Контрольные дойки'].append([999999, DATE, 25, None, None, None, 50])
    sheets['Ветжурнал'].append([DATE, cows[0][1], 'Кетоз', 'Пропиленгликоль', '300 мл', 'перорально', 5, 0, 'Нурланова Д.'])
    return sheets


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    connection = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + '?mode=ro', uri=True)
    write_xlsx(sys.argv[2], demo(connection))
    connection.close()
    print('Создан', sys.argv[2])
