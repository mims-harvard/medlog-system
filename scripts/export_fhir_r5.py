import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import NAMESPACE_URL, UUID, uuid5


EVENT_TYPES = {
    'inputs': 'inference-start',
    'artifact': 'internal-artifact',
    'output': 'human-output',
    'outcome': 'outcome',
    'feedback': 'user-feedback',
}


def reference_type(ref):
    if 'type' in ref:
        return ref['type'].rsplit('/', 1)[-1]
    path = urlsplit(ref.get('reference', '')).path.split('/_history/', 1)[0]
    return path.rsplit('/', 2)[-2] if '/' in path else None


def audit_event(event_id, event_type, fhir, observer, caller, requestor, code_system, recorded):
    agents, entities, context = [], [], {}
    for ref in fhir.get('references', []):
        role = ref['role']
        who = {key: value for key, value in ref.items() if key != 'role'}
        kind = reference_type(who)
        if role == 'caller':
            agents.append({'who': who, 'requestor': requestor})
        elif role == 'user':
            agents.append({'who': who, 'requestor': False})
        elif (role, kind) in (('target', 'Patient'), ('encounter', 'Encounter')):
            field = 'patient' if role == 'target' else 'encounter'
            if field in context:
                entities.append({'what': who})
            else:
                context[field] = who
        else:
            entities.append({'what': who})

    if not any(ref['role'] == 'caller' for ref in fhir.get('references', [])):
        if not caller:
            raise ValueError('caller reference is required')
        agents.insert(0, {'who': {'reference': caller}, 'requestor': requestor})

    audit = {
        'resourceType': 'AuditEvent',
        'id': event_id,
        'code': {'coding': [{'system': code_system, 'code': event_type}]},
        'recorded': recorded,
        'agent': agents,
        'source': {'observer': {'reference': observer}},
        **context,
    }
    if 'occurred_period' in fhir:
        audit['occurredPeriod'] = fhir['occurred_period']
    if entities:
        audit['entity'] = entities
    return audit


def provenance_resources(event_id, recorded, prov, references):
    targets, inputs, agents = {}, {}, {}
    for relation in prov.get('relations', []):
        source, target = relation['source'], relation['target']
        if relation['type'] == 'wasGeneratedBy' and source in references:
            targets.setdefault(target, []).append({'reference': references[source]})
        elif relation['type'] == 'used' and target in references:
            inputs.setdefault(source, []).append({'role': 'source', 'what': {'reference': references[target]}})
        elif relation['type'] == 'wasAssociatedWith' and target in references:
            agents.setdefault(source, []).append({'who': {'reference': references[target]}})
    for activity, generated in targets.items():
        if activity not in agents:
            continue
        resource = {
            'resourceType': 'Provenance',
            'id': str(uuid5(NAMESPACE_URL, f'urn:uuid:{event_id}#{activity}')),
            'recorded': recorded,
            'target': generated,
            'agent': agents[activity],
        }
        if activity in inputs:
            resource['entity'] = inputs[activity]
        yield resource


def export_bundle(lines, *, observer, caller, requestor, code_system, recorded, prov_references):
    entries, seen = [], set()
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            if not isinstance(event, dict):
                raise ValueError('expected a MedLog event object')
            event_id = str(UUID(event['event_id']))
            if event_id in seen:
                raise ValueError('duplicate event ID')
            event_types = [kind for key, kind in EVENT_TYPES.items() if key in event]
            if len(event_types) != 1:
                raise ValueError('expected exactly one MedLog event type')
            context = event.get('semantic_context', {})
            fhir = context.get('fhir', {})
            if fhir and fhir.get('version') != '5.0.0':
                raise ValueError('FHIR references must declare version 5.0.0')
            instant = fhir.get('recorded', recorded)
            if not instant or datetime.fromisoformat(instant.replace('Z', '+00:00')).tzinfo is None:
                raise ValueError('recording instant with timezone is required')
            resources = [audit_event(event_id, event_types[0], fhir, observer, caller, requestor, code_system, instant)]
            resources.extend(provenance_resources(event_id, instant, context.get('provenance', {}), prov_references))
        except (AttributeError, KeyError, TypeError, ValueError) as error:
            raise ValueError(f'Line {number}: {error}') from error
        seen.add(event_id)
        entries.extend({'fullUrl': 'urn:uuid:' + resource['id'], 'resource': resource} for resource in resources)
    return {'resourceType': 'Bundle', 'type': 'collection', 'entry': entries}


def main():
    parser = argparse.ArgumentParser(description='Export MedLog event JSONL as a FHIR R5 collection Bundle.')
    parser.add_argument('--observer', required=True, help='Audit observer FHIR reference')
    parser.add_argument('--caller', help='Fallback immediate caller FHIR reference')
    parser.add_argument('--requestor', required=True, choices=('yes', 'no'), help='Whether the caller initiated the event')
    parser.add_argument('--code-system', required=True, help='Local audit activity code system URI')
    parser.add_argument('--recorded', help='Fallback captured recording instant')
    parser.add_argument('--prov-references', type=Path, help='JSON object mapping PROV URIs to FHIR references')
    args = parser.parse_args()
    try:
        references = json.loads(args.prov_references.read_text(encoding='utf-8')) if args.prov_references else {}
        if not isinstance(references, dict) or not all(isinstance(ref, str) and ref for ref in references.values()):
            raise ValueError('PROV mappings must be a JSON object with nonempty FHIR reference values')
        bundle = export_bundle(
            sys.stdin, observer=args.observer, caller=args.caller, requestor=args.requestor == 'yes',
            code_system=args.code_system, recorded=args.recorded, prov_references=references,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    json.dump(bundle, sys.stdout, indent=2)
    print()


if __name__ == '__main__':
    main()
