"""Offline integrity tests for the PUBLIC fictional workshop package."""
from pathlib import Path
import csv
from datetime import datetime
import hashlib
import importlib.util
import io
import re
import subprocess
import sys
import unittest
import zipfile
import xml.etree.ElementTree as ET

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / 'materials' / 'JAIX_1203_실습'
ZIP = BASE / 'JAIX_1203_실습자료_v1.zip'
EXPECTED = {
    '00_시작안내.txt', 'TOOL_GUIDE.md',
    '원본/01_회의준비_요청문.txt', '원본/02_회의계획_빈서식.hwpx',
    '원본/03_검토자료.txt', '원본/04_가상일정표.csv',
    '원본/05_검토체크리스트.txt', '작업본/00_여기에_결과를_저장하세요.txt',
}
KEYS = {'회의명', '목적', '일정후보', '참석대상', '논의안건', '준비자료', '장소', '예산', '추가확인'}


def texts(path):
    if path.suffix == '.hwpx':
        with zipfile.ZipFile(path) as z:
            for n in z.namelist():
                if n.endswith(('.xml', '.hpf', '.txt', '.rdf')):
                    yield n, z.read(n).decode('utf-8')
    else:
        yield str(path.relative_to(BASE)), path.read_text(encoding='utf-8-sig')


class MaterialsTest(unittest.TestCase):
    def test_archive_exact_manifest_and_bytes(self):
        with zipfile.ZipFile(ZIP) as z:
            self.assertIsNone(z.testzip())
            names = z.namelist()
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(set(names), {'JAIX_1203_실습/' + n for n in EXPECTED})
            for name in EXPECTED:
                self.assertEqual(z.read('JAIX_1203_실습/' + name), (ROOT / name).read_bytes())
                self.assertNotRegex(name, r'[<>:"|?*]')

    def test_request_copies_identical(self):
        original = (ROOT / '원본/01_회의준비_요청문.txt').read_text()
        self.assertEqual(original, (BASE / 'distribution/slack-request-copy.txt').read_text())
        email = (BASE / 'distribution/email-draft.txt').read_text()
        self.assertEqual(email.split('\n\n', 1)[1], original)
        self.assertIn('[소모임 실습용]', original)
        self.assertIn('가상 업무 메일', original)
        self.assertIn('실제 제출 의무는 없습니다', original)

    def test_schedule_has_one_valid_common_hour(self):
        data = (ROOT / '원본/04_가상일정표.csv').read_bytes()
        self.assertTrue(data.startswith(b'\xef\xbb\xbf'))
        rows = list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'))))
        self.assertEqual(len(rows), 9)
        groups = {}
        for row in rows:
            self.assertEqual(row['시간대'], 'Asia/Seoul')
            key = (row['날짜'], row['시작'], row['종료'])
            start = datetime.fromisoformat(row['날짜'] + 'T' + row['시작'])
            end = datetime.fromisoformat(row['날짜'] + 'T' + row['종료'])
            self.assertEqual((end - start).total_seconds(), 3600)
            people = groups.setdefault(key, {})
            self.assertNotIn(row['참석자'], people)
            people[row['참석자']] = row['상태']
        for group in groups.values():
            self.assertEqual(set(group), {'연구원 A', '연구원 B', '연구원 C'})
        free = [slot for slot, values in groups.items() if all(s == '가능' for s in values.values())]
        self.assertEqual(free, [('2026-12-07', '14:00', '15:00')])

    def test_form_xml_placeholders_and_public_metadata(self):
        path = ROOT / '원본/02_회의계획_빈서식.hwpx'
        with zipfile.ZipFile(path) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.namelist()[0], 'mimetype')
            self.assertEqual(z.getinfo('mimetype').compress_type, zipfile.ZIP_STORED)
            for n in z.namelist():
                if n.endswith(('.xml', '.hpf', '.rdf')):
                    ET.fromstring(z.read(n))
            xml = z.read('Contents/section0.xml').decode()
            self.assertEqual(set(re.findall(r'\{\{([^}]+)\}\}', xml)), KEYS)
            hpf = z.read('Contents/content.hpf').decode()
            self.assertIn('JAIX Workshop', hpf)
            self.assertFalse(any(n.startswith('BinData/') for n in z.namelist()))
            self.assertLess(len(z.read('Preview/PrvImage.png')), 100)

    def test_no_private_data_in_participant_assets(self):
        # These patterns forbid live workspace IDs, user directories, addresses,
        # secrets and inherited names. Source code is not a participant asset.
        patterns = [r'/Users/[^/\s]+', r'C:\\Users\\[^\\\s]+', r'\b[UCTF][0-9A-Z]{10,}\b',
                    r'xox[bpars]-[A-Za-z0-9-]+', r'sk-[A-Za-z0-9]{16,}',
                    r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
                    r'https?://[^/\s]+\.slack\.com/(?:archives|docs)/']
        for rel in EXPECTED:
            for name, text in texts(ROOT / rel):
                self.assertNotIn('\ufffd', text, name)
                for pattern in patterns:
                    self.assertIsNone(re.search(pattern, text), (name, pattern))

    def test_document_links_and_slide_structure(self):
        for doc in [BASE / 'README.md', BASE / 'prompts.md', BASE / 'facilitator.md']:
            for target in re.findall(r'\]\((\./[^)#]+)', doc.read_text()):
                self.assertTrue((doc.parent / target).exists(), (doc.name, target))
        html = (BASE / 'slides.html').read_text()
        self.assertEqual(len(re.findall(r'<section id="slide-\d+"', html)), 12)
        self.assertIn('localStorage', html)
        self.assertIn('@media print', html)
        self.assertNotRegex(html, r'(?:src|href)=[\"\']https?://')

    def test_hash_and_reproducible_build(self):
        before = ZIP.read_bytes()
        expected = (BASE / 'SHA256SUMS').read_text().split()[0]
        self.assertEqual(hashlib.sha256(before).hexdigest(), expected)
        subprocess.run([sys.executable, str(BASE / 'tools/build_materials.py')], check=True, capture_output=True)
        self.assertEqual(before, ZIP.read_bytes())


if __name__ == '__main__':
    unittest.main()
