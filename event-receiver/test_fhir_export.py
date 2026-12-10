import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / 'docs' / 'examples'
sys.path.insert(0, str(ROOT / 'scripts'))

from export_fhir_r5 import export_bundle


RECORDED = '2026-09-19T16:00:00Z'
OPTIONS = {
    'observer': 'Device/medlog-receiver', 'caller': 'Device/calling-service',
    'requestor': True, 'code_system': 'https://example.org/fhir/CodeSystem/medlog-events',
    'recorded': RECORDED,
}


class FhirExportTests(unittest.TestCase):
    def test_synthetic_episode_exports_audit_events(self):
        case = json.loads((EXAMPLES / 'outcome-swap.json').read_text(encoding='utf-8'))
        events = case['interaction'] + case['outcomes']
        result = subprocess.run(
            [sys.executable, str(ROOT / 'scripts' / 'export_fhir_r5.py'),
             '--observer', OPTIONS['observer'], '--caller', OPTIONS['caller'], '--requestor', 'yes',
             '--code-system', OPTIONS['code_system'], '--recorded', RECORDED],
            input='\n'.join(json.dumps(event['payload']) for event in events),
            text=True, capture_output=True, check=True,
        )
        bundle = json.loads(result.stdout)
        self.assertEqual((bundle['resourceType'], bundle['type']), ('Bundle', 'collection'))
        self.assertEqual(len(bundle['entry']), len(events))
        for entry, event in zip(bundle['entry'], events):
            audit = entry['resource']
            self.assertEqual(entry['fullUrl'], 'urn:uuid:' + event['payload']['event_id'])
            self.assertEqual(audit['resourceType'], 'AuditEvent')
            self.assertEqual(audit['code']['coding'][0]['code'], event['type'])
            self.assertEqual(audit['recorded'], RECORDED)
            self.assertNotIn('outcome', audit)
            self.assertNotIn('occurredPeriod', audit)

    def test_structured_references_and_provenance_map_to_r5(self):
        event = json.loads((EXAMPLES / 'semantic-inference.json').read_text(encoding='utf-8'))
        source, generated, agent, activity = ('urn:example:' + name for name in ('input', 'output', 'agent', 'activity'))
        event['semantic_context']['provenance'] = {
            'relations': [
                {'type': 'wasGeneratedBy', 'source': generated, 'target': activity},
                {'type': 'used', 'source': activity, 'target': source},
                {'type': 'wasAssociatedWith', 'source': activity, 'target': agent},
            ],
        }
        refs = {source: 'DocumentReference/note1', generated: 'DocumentReference/summary1', agent: 'Device/model1'}
        bundle = export_bundle([json.dumps(event)], **OPTIONS, prov_references=refs)
        audit, prov = (entry['resource'] for entry in bundle['entry'])
        expected = json.loads((EXAMPLES / 'fhir-auditevent.json').read_text(encoding='utf-8'))
        del expected['action']
        self.assertEqual(audit, expected)
        self.assertEqual(prov['resourceType'], 'Provenance')
        self.assertEqual(prov['target'], [{'reference': 'DocumentReference/summary1'}])
        self.assertEqual(prov['entity'], [{'role': 'source', 'what': {'reference': 'DocumentReference/note1'}}])
        self.assertEqual(prov['agent'], [{'who': {'reference': 'Device/model1'}}])
        self.assertEqual(prov['recorded'], audit['recorded'])

    def test_r4_references_are_rejected(self):
        event = json.loads((EXAMPLES / 'semantic-inference.json').read_text(encoding='utf-8'))
        event['semantic_context']['fhir']['version'] = '4.0.1'
        with self.assertRaisesRegex(ValueError, r'Line 1: FHIR references must declare version 5\.0\.0'):
            export_bundle([json.dumps(event)], **OPTIONS, prov_references={})
