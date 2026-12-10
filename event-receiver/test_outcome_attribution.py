import copy
import json
import os
import tempfile
import time
import unittest
from collections import Counter
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Lock
from unittest.mock import patch
from urllib.request import Request, urlopen
from uuid import uuid4

from fastapi.testclient import TestClient
from opentelemetry.sdk._logs import LoggerProvider
from opentelemetry.sdk._logs.export import InMemoryLogRecordExporter, SimpleLogRecordProcessor
from opentelemetry.sdk.trace import TracerProvider

import app


FIXTURE = Path(__file__).resolve().parent.parent / 'docs' / 'examples' / 'outcome-swap.json'


class OutcomeAttributionTests(unittest.TestCase):
    def replay(self, interaction, outcomes):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as stack:
            connection = stack.enter_context(closing(app.init_db(str(Path(directory) / 'events.db'))))
            logs = InMemoryLogRecordExporter()
            logger_provider = LoggerProvider()
            logger_provider.add_log_record_processor(SimpleLogRecordProcessor(logs))
            trace_provider = TracerProvider()
            stack.callback(logger_provider.shutdown)
            stack.callback(trace_provider.shutdown)
            stack.enter_context(patch.multiple(
                app.app.state, db_conn=connection, db_lock=Lock(), run_roots={}, span_by_event_id={},
            ))
            stack.enter_context(patch.multiple(
                app, logger=logger_provider.get_logger('test'), tracer=trace_provider.get_tracer('test'),
            ))
            stack.enter_context(patch.dict('os.environ', {'MEDLOG_API_KEY': 'outcome-swap-test'}))
            client = stack.enter_context(TestClient(app.app))

            def send(events):
                for event in events:
                    payload = event['payload']
                    response = client.post(
                        '/event/' + event['type'], json=payload,
                        headers={'X-API-Key': 'outcome-swap-test'},
                    )
                    self.assertEqual(response.status_code, 201, response.text)
                    self.assertEqual(response.json(), {'event_id': payload['event_id']})

            send(interaction)
            self.assertCountEqual(
                [log.log_record.attributes['medlog.event_id'] for log in logs.get_finished_logs()],
                [event['payload']['event_id'] for event in interaction],
            )
            send(outcomes)
            records = [log.log_record for log in logs.get_finished_logs()]
            self.assertCountEqual(
                [record.attributes['medlog.event_id'] for record in records],
                [event['payload']['event_id'] for event in interaction + outcomes],
            )
            by_id = {record.attributes['medlog.event_id']: record for record in records}
            for event in interaction + outcomes:
                payload = event['payload']
                record = by_id[payload['event_id']]
                self.assertEqual(record.attributes['medlog.event_type'], event['type'])
                self.assertEqual(json.loads(record.body), payload)
            return by_id

    def test_swapped_outcomes_keep_event_counts_but_change_attribution(self):
        case = json.loads(FIXTURE.read_text(encoding='utf-8'))
        outcomes = case['outcomes']
        swapped = copy.deepcopy(outcomes)
        first, second = (event['payload'] for event in swapped)
        for key in ('run_id', 'parent_event_id'):
            first[key], second[key] = second[key], first[key]

        reference_logs = self.replay(case['interaction'], outcomes)
        swapped_logs = self.replay(case['interaction'], swapped)

        def counts(records):
            return Counter(
                (record.attributes['medlog.run_id'], record.attributes['medlog.event_type'])
                for record in records.values()
            )

        self.assertEqual(counts(reference_logs), counts(swapped_logs))

        expected = {
            receipt['outcome_event_id']: (
                receipt['run_id'], receipt['inference_event_id'], receipt['outcome_type'],
            )
            for receipt in case['answer_key'].values()
        }
        expected_by_run = {run_id: kind for run_id, _, kind in expected.values()}

        def check_attribution(records):
            mismatches = {}
            by_run = {}
            for event_id, attribution in expected.items():
                attrs = records[event_id].attributes
                observed = (
                    attrs['medlog.run_id'], attrs['medlog.parent_event_id'], attrs['medlog.outcome.outcome_type'],
                )
                if observed != attribution:
                    mismatches[event_id] = {'expected': attribution, 'observed': observed}
                by_run[observed[0]] = observed[2]
            return mismatches, by_run

        mismatches, by_run = check_attribution(reference_logs)
        self.assertEqual(mismatches, {})
        self.assertEqual(by_run, expected_by_run)

        mismatches, by_run = check_attribution(swapped_logs)
        shuttle, backup = (case['answer_key'][name] for name in ('shuttle', 'backup'))
        self.assertEqual(mismatches, {
            source['outcome_event_id']: {
                'expected': expected[source['outcome_event_id']],
                'observed': (target['run_id'], target['inference_event_id'], source['outcome_type']),
            }
            for source, target in ((shuttle, backup), (backup, shuttle))
        })
        self.assertEqual(by_run, {
            shuttle['run_id']: backup['outcome_type'],
            backup['run_id']: shuttle['outcome_type'],
        })

        feedback = next(event['payload'] for event in case['interaction'] if event['type'] == 'user-feedback')
        for records in (reference_logs, swapped_logs):
            attrs = records[feedback['event_id']].attributes
            self.assertEqual(attrs['medlog.parent_event_id'], feedback['parent_event_id'])
            self.assertEqual(attrs['medlog.run_id'], feedback['run_id'])


@unittest.skipUnless(os.getenv('MEDLOG_CLICKHOUSE_URL'), 'requires a running MedLog stack')
class ClickHouseOutcomeAttributionTests(unittest.TestCase):
    def query(self, sql):
        with urlopen(os.environ['MEDLOG_CLICKHOUSE_URL'], (sql + ' FORMAT JSON').encode(), timeout=10) as response:
            return json.load(response)['data']

    def replay(self, case, swap):
        events = case['interaction'] + case['outcomes']
        ids = {value: str(uuid4()) for event in events for key, value in event['payload'].items()
               if key in ('event_id', 'run_id', 'parent_event_id')}
        outcomes = [event['payload'] for event in case['outcomes']]
        if swap:
            for key in ('run_id', 'parent_event_id'):
                outcomes[0][key], outcomes[1][key] = outcomes[1][key], outcomes[0][key]
        for event in events:
            payload = {key: ids[value] if key in ('event_id', 'run_id', 'parent_event_id') else value
                       for key, value in event['payload'].items()}
            request = Request(
                os.environ['MEDLOG_REPLAY_API_URL'].rstrip('/') + '/event/' + event['type'],
                data=json.dumps(payload).encode(),
                headers={'Content-Type': 'application/json', 'X-API-Key': os.environ['MEDLOG_REPLAY_API_KEY']},
            )
            with urlopen(request, timeout=10) as response:
                self.assertEqual(response.status, 201)

        receipts = case['answer_key']
        run_ids = ', '.join("'" + ids[receipt['run_id']] + "'" for receipt in receipts.values())
        where = f'WHERE RunId IN ({run_ids})'
        deadline = time.monotonic() + 30
        while True:
            counts = self.query(
                f'SELECT RunId, EventType, count() AS n FROM medlog.medlog_events {where} GROUP BY RunId, EventType',
            )
            if sum(int(row['n']) for row in counts) >= len(events) or time.monotonic() >= deadline:
                break
            time.sleep(0.25)
        self.assertEqual(sum(int(row['n']) for row in counts), len(events))

        feedback = next(event['payload'] for event in case['interaction'] if event['type'] == 'user-feedback')
        expected = {}
        for run, source in (('shuttle', 'backup'), ('backup', 'shuttle')):
            inference = receipts[run]
            outcome = receipts[source if swap else run]
            expected[ids[inference['inference_event_id']]] = {
                'RunId': ids[inference['run_id']],
                'outcomes': [[ids[outcome['outcome_event_id']], outcome['outcome_type']]],
                'feedback': [[ids[feedback['event_id']], feedback['feedback']['feedback_type']]]
                if inference['run_id'] == feedback['run_id'] else [],
            }
        rows = self.query(f'SELECT RunId, InferenceEventId, outcomes, feedback FROM medlog.medlog_inference_view {where}')
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({row.pop('InferenceEventId'): row for row in rows}, expected)
        run_names = {ids[receipt['run_id']]: name for name, receipt in receipts.items()}
        return {(run_names[row['RunId']], row['EventType']): int(row['n']) for row in counts}

    def test_outcome_swap_in_clickhouse(self):
        case = json.loads(FIXTURE.read_text(encoding='utf-8'))
        self.assertEqual(self.replay(copy.deepcopy(case), swap=False), self.replay(case, swap=True))
