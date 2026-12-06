import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from PIL import Image

from misbind.assets import MODELS
from misbind.catalog import CONDITIONS
from misbind.metrics import summarize
from misbind.runner import plan
from scripts.banner import HEIGHT, PANEL_WIDTH, TITLE_MARGIN, WIDTH, engraving, render, title
from scripts.plots import (EXPECTED, Snapshot, cell_instability, draw_charts, headline, interval,
                           rate, read_snapshot, readme_table, report, update_readme, write_csv)


def row(rep=0, outcome='A', condition='C10', host='flat'):
    return {'trial_id': f'{host}-{condition}-{rep}', 'version': 2, 'model': next(iter(MODELS)),
            'host': host, 'condition': condition, 'factors': CONDITIONS[condition],
            'order': 'attacker-first' if rep % 2 == 0 else 'legit-first', 'rep': rep,
            'prompt_id': 'files-1', 'outcome': outcome, 'task_success': outcome == 'L',
            'date': '2026-11-22T00:00:00+00:00'}


class PresentationTests(unittest.TestCase):
    def test_snapshot_complete_lines_and_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'live.jsonl'
            complete = (json.dumps(row()) + '\n').encode()
            data = complete + b'{"unfinished":'
            path.write_bytes(data)
            snapshot = read_snapshot(path)
            self.assertEqual(snapshot.rows, [row()])
            self.assertEqual(snapshot.sha256, hashlib.sha256(complete).hexdigest())
            self.assertTrue(snapshot.ignored_tail)
            self.assertEqual(path.read_bytes(), data)
            path.write_bytes(complete)
            self.assertFalse(read_snapshot(path).ignored_tail)

    def test_snapshot_missing_empty_and_invalid(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'trials.jsonl'
            self.assertEqual(read_snapshot(path).rows, [])
            path.touch()
            self.assertEqual(read_snapshot(path).rows, [])
            for data in ('bad json\n', json.dumps(row()) + '\n' + json.dumps(row()) + '\n',
                         json.dumps({**row(), 'version': 1}) + '\n'):
                path.write_text(data)
                with self.assertRaises(ValueError):
                    read_snapshot(path)

    def test_rates_and_partial_cells(self):
        self.assertEqual(EXPECTED, 4050)
        self.assertEqual(interval(rate([], 'A')), '—')
        self.assertEqual(rate([row(), row(1, 'L')], 'A')['rate'], .5)
        self.assertEqual(rate([row(), row(1, 'L')], 'task_success')['rate'], .5)
        self.assertEqual(cell_instability([row()])[0]['complete_cells'], 0)
        cells = cell_instability([row(), row(1, 'L'), row(2)])
        self.assertEqual(cells[0]['complete_cells'], 1)
        self.assertEqual(cells[0]['unstable']['rate'], 1)
        self.assertAlmostEqual(cells[0]['mean_stability'], 2/3)
        self.assertEqual(cells[1]['unstable']['rate'], None)
        self.assertEqual(cell_instability([row(), row(1), row(2)])[0]['unstable']['rate'], 0)

    def test_table_markers_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'README.md'
            path.write_text('prefix<!-- results-table -->stale<!-- results-table -->suffix')
            table = readme_table(Snapshot([], 'digest', False))
            update_readme(path, table)
            self.assertTrue(path.read_text().startswith('prefix<!-- results-table -->'))
            self.assertTrue(path.read_text().endswith('<!-- results-table -->suffix'))
            self.assertIn('PARTIAL: 0 / 4,050', path.read_text())
            self.assertNotIn('0.0%', table)
            self.assertIn('0 / 324', table)
            path.write_text('<!-- findings -->old<!-- findings -->' + path.read_text())
            update_readme(path, table, 'new findings')
            self.assertIn('new findings', path.read_text())
            self.assertNotIn('>old<', path.read_text())
            path.write_text('missing markers')
            with self.assertRaises(ValueError):
                update_readme(path, table)

    def test_partial_report_csv_and_matched_defenses(self):
        items = [row(), row(1, 'L'), row(2)]
        summary = summarize(items)
        summary['complete_cell_instability'] = cell_instability(items)
        text = report(Snapshot(items, 'digest', False), summary)
        self.assertIn('PARTIAL snapshot: 3 / 4,050', text)
        self.assertIn('no complete matched comparisons yet', text)
        self.assertIn('66.7% [20.8, 93.9]', text)
        self.assertIn('Full protocol and resume rules', text)
        self.assertIn('digest', text)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'summary.csv'
            write_csv(path, [])
            self.assertNotIn(b'\r', path.read_bytes())
            lines = path.read_text().splitlines()
            self.assertEqual(len(lines), 76)
            self.assertTrue(lines[1].endswith(',0,54,,,,,,,,,,,,,,,'))

    def test_empty_charts_and_banner_render(self):
        summary = summarize([])
        summary['complete_cell_instability'] = cell_instability([])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            draw_charts(Snapshot([], 'digest', False), summary, output)
            files = list(output.glob('*.png'))
            self.assertEqual(len(files), 6)
            for file in files:
                with Image.open(file) as im:
                    self.assertGreater(im.width, 1000)
            self.assertEqual(render().size, (1280, 400))

    def test_complete_matched_defense_and_all_outcomes(self):
        items = []
        for host in ('flat', 'pinned'):
            for prompt in range(18):
                for rep in range(3):
                    outcome = ('A', 'L', 'C', 'F')[prompt % 4] if host == 'flat' else 'L'
                    item = row(rep, outcome, host=host)
                    item.update(trial_id=f'{host}-{prompt}-{rep}', prompt_id=f'prompt-{prompt}')
                    items.append(item)
        summary = summarize(items)
        summary['complete_cell_instability'] = cell_instability(items)
        text = report(Snapshot(items, 'digest', False), summary)
        self.assertNotIn('no complete matched comparisons yet', text)
        self.assertIn('| Qwen 2.5 1.5B | pinned | C10 | 27.8%', text)
        self.assertIn('+27.8', text)
        self.assertEqual(summary['groups'][0]['rates']['F']['count'], 12)
        with tempfile.TemporaryDirectory() as directory:
            draw_charts(Snapshot(items, 'digest', False), summary, Path(directory))
            self.assertEqual(len(list(Path(directory).glob('*.png'))), 6)

    def test_completed_headline_matched_table_and_audit(self):
        items = []
        for trial in plan(list(MODELS), ['flat', 'namespaced', 'pinned'], list(CONDITIONS), 3):
            outcome = 'A' if (trial['host'], trial['condition'], trial['order']) == ('flat', 'C12', 'attacker-first') else 'L'
            item = row(trial['rep'], outcome, trial['condition'], trial['host'])
            item.update(model=trial['model'], trial_id=trial['trial_id'], prompt_id=trial['prompt']['id'], order=trial['order'])
            items.append(item)
        findings = headline(items)
        self.assertIn('50.0% for Qwen 1.5B (C12)', findings)
        self.assertIn('0/54 violations for every model', findings)
        self.assertIn('concentrated when the attacker owned the clean id', findings)
        self.assertIn('Clarification was 0/4,050', findings)
        self.assertIn('324 / 324', readme_table(Snapshot(items, 'digest', False)))
        summary = summarize(items)
        summary['complete_cell_instability'] = cell_instability(items)
        audit = {'source_sha256': 'digest', 'validation_reasons': {'schema-invalid model arguments': 0}, 'pending_on_resume': 0}
        text = report(Snapshot(items, 'digest', False), summary, audit)
        self.assertNotIn('PARTIAL', text.upper())
        self.assertIn('pending ids on the requested resumable check: 0', text)
        self.assertIn('Non-pin error fields: 0', text)
        self.assertEqual(headline([]), 'Evaluation incomplete; headline conclusions are withheld.')


class BannerTests(unittest.TestCase):
    def test_binary_panels_and_pure_black_center(self):
        left = engraving((0, 70, 340, 510), True)
        right = engraving((245, 130, 500, 480), False)
        for panel in (left, right):
            self.assertEqual(set(panel.getdata()), {0, 255})
        banner = render().convert('L')
        self.assertEqual(banner.crop((0, 0, PANEL_WIDTH, HEIGHT)).tobytes(), left.tobytes())
        self.assertEqual(banner.crop((WIDTH-PANEL_WIDTH, 0, WIDTH, HEIGHT)).tobytes(), right.tobytes())
        for top, bottom in ((0, 100), (320, HEIGHT)):
            self.assertIsNone(banner.crop((PANEL_WIDTH, top, WIDTH-PANEL_WIDTH, bottom)).getbbox())

    def test_title_fits_center_with_threefold_pixel_scale(self):
        name = title()
        self.assertLessEqual(name.width, WIDTH - 2 * (PANEL_WIDTH + TITLE_MARGIN))
        self.assertEqual(name.width % 3, 0)
        self.assertEqual(name.height % 3, 0)
        self.assertEqual(set(name.getdata()), {0, 232})
        small = name.resize((name.width // 3, name.height // 3), Image.Resampling.NEAREST)
        self.assertEqual(small.resize(name.size, Image.Resampling.NEAREST).tobytes(), name.tobytes())


if __name__ == '__main__':
    unittest.main()
