from pathlib import Path

import pytest
import yaml

from easysam.generate import generate
from easysam.load import resources as load_resources


def _register_sam_constructors():
    def get_att_constructor(loader, node):
        return {'Fn::GetAtt': loader.construct_scalar(node).split('.')}

    def sub_constructor(loader, node):
        return {'Fn::Sub': loader.construct_scalar(node)}

    def ref_constructor(loader, node):
        return {'Ref': loader.construct_scalar(node)}

    yaml.SafeLoader.add_constructor('!GetAtt', get_att_constructor)
    yaml.SafeLoader.add_constructor('!Sub', sub_constructor)
    yaml.SafeLoader.add_constructor('!Ref', ref_constructor)


DEPLOY_CTX = {'environment': 'dev', 'target_region': 'us-east-1'}


def _write_app(tmp_path: Path, resources: str) -> Path:
    (tmp_path / 'resources.yaml').write_text(resources, encoding='utf-8')
    return tmp_path


def _load(tmp_path: Path, resources: str):
    errors: list[str] = []
    data = load_resources(_write_app(tmp_path, resources), [], DEPLOY_CTX, errors)
    return data, errors


@pytest.fixture(scope='module')
def example_template():
    _register_sam_constructors()
    example_path = Path('example/dlqfeatures')
    resources_data, errors = generate({'verbose': True}, example_path, [], DEPLOY_CTX)
    assert not errors
    template = yaml.safe_load((example_path / 'template.yml').read_text(encoding='utf-8'))
    return template['Resources']


def test_dlq_queue_and_redrive_policy(example_template):
    lprefix = 'dlqfeatures'
    jobs = example_template[f'{lprefix}jobsQueue']['Properties']
    assert jobs['RedrivePolicy'] == {
        'deadLetterTargetArn': {'Fn::GetAtt': [f'{lprefix}jobsdlqQueue', 'Arn']},
        'maxReceiveCount': 3,
    }

    dlq = example_template[f'{lprefix}jobsdlqQueue']['Properties']
    assert dlq['QueueName'] == {'Fn::Sub': f'{lprefix}-jobs-dlq-${{Stage}}'}
    assert dlq['MessageRetentionPeriod'] == 1209600
    assert 'RedrivePolicy' not in dlq
    assert 'FifoQueue' not in dlq


def test_dlq_usable_in_polls(example_template):
    watcher = example_template['dlqwatcherFunction']['Properties']
    assert {'SQSPollerPolicy': {'QueueName': {'Fn::GetAtt': ['dlqfeaturesjobsdlqQueue', 'QueueName']}}} in watcher[
        'Policies'
    ]
    assert watcher['Events']['jobsdlqSQSEvent']['Properties']['Queue'] == {
        'Fn::GetAtt': ['dlqfeaturesjobsdlqQueue', 'Arn']
    }


def test_poll_scaling_and_batch_failures(example_template):
    event = example_template['workerFunction']['Properties']['Events']['jobsSQSEvent']['Properties']
    assert event['ScalingConfig'] == {'MaximumConcurrency': 10}
    assert event['FunctionResponseTypes'] == ['ReportBatchItemFailures']
    assert event['BatchSize'] == 5

    plain = example_template['dlqwatcherFunction']['Properties']['Events']['jobsdlqSQSEvent']['Properties']
    assert 'ScalingConfig' not in plain
    assert 'FunctionResponseTypes' not in plain


def test_bucket_lifecycle(example_template):
    bucket = example_template['dlqfeaturesdataBucket']['Properties']
    assert bucket['LifecycleConfiguration']['Rules'] == [
        {'Id': 'lifecycle-1', 'Status': 'Enabled', 'Prefix': 'tmp/', 'ExpirationInDays': 7},
        {
            'Id': 'lifecycle-2',
            'Status': 'Enabled',
            'Prefix': 'uploads/',
            'ExpirationInDays': 30,
            'AbortIncompleteMultipartUpload': {'DaysAfterInitiation': 2},
        },
    ]


def test_invoke_permission(example_template):
    policies = example_template['workerFunction']['Properties']['Policies']
    statements = [p for p in policies if isinstance(p, dict) and 'Statement' in p]
    invoke = [s for p in statements for s in p['Statement'] if s.get('Action') == ['lambda:InvokeFunction']]
    assert len(invoke) == 1
    assert invoke[0]['Resource'] == [
        {'Fn::Sub': 'arn:${AWS::Partition}:lambda:${AWS::Region}:${AWS::AccountId}:function:reporter-${Stage}'}
    ]

    reporter = example_template['reporterFunction']['Properties']['Policies']
    assert not any('lambda:InvokeFunction' in str(p) for p in reporter)


def test_dlq_defaults_and_fifo(tmp_path):
    data, errors = _load(
        tmp_path,
        'prefix: T\nqueues:\n  plain:\n    dlq: {}\n  ordered:\n    fifo: true\n    dlq:\n      maxreceivecount: 2\n',
    )
    assert not errors
    assert data['queues']['plain']['dlq'] == {'maxreceivecount': 5}
    assert data['queues']['plain-dlq'] == {'message_retention_period': 1209600}
    assert data['queues']['ordered-dlq'] == {'message_retention_period': 1209600, 'fifo': True}


def test_dlq_name_conflict(tmp_path):
    _, errors = _load(tmp_path, 'prefix: T\nqueues:\n  jobs:\n    dlq: {}\n  jobs-dlq:\n')
    assert any('conflicts' in e for e in errors)


@pytest.mark.parametrize(
    'snippet',
    [
        'queues:\n  q:\n    dlq:\n      maxreceivecount: 0\n',
        'queues:\n  q:\n    dlq:\n      unknown: 1\n',
        'queues:\n  q:\nfunctions:\n  f:\n    uri: x\n    polls:\n      - name: q\n        maxconcurrency: 1\n',
        'queues:\n  q:\nfunctions:\n  f:\n    uri: x\n    polls:\n      - name: q\n        maxconcurrency: 1001\n',
        'queues:\n  q:\nfunctions:\n  f:\n    uri: x\n    polls:\n      - name: q\n        reportbatchfailures: 1\n',
        'buckets:\n  b:\n    public: false\n    lifecycle:\n      - prefix: a/\n',
        'buckets:\n  b:\n    public: false\n    lifecycle:\n      - expirationdays: 3\n',
        'buckets:\n  b:\n    public: false\n    lifecycle:\n      - prefix: a/\n        expirationdays: 0\n',
        'functions:\n  f:\n    uri: x\n    invoke:\n      - missing\n',
    ],
)
def test_invalid_configs_rejected(tmp_path, snippet):
    _, errors = _load(tmp_path, f'prefix: T\n{snippet}')
    assert errors


def test_features_absent_leave_output_unchanged(tmp_path):
    _register_sam_constructors()
    app = _write_app(
        tmp_path,
        'prefix: T\nbuckets:\n  b:\n    public: false\nqueues:\n  q:\n',
    )
    _, errors = generate({'verbose': True}, app, [], DEPLOY_CTX)
    assert not errors
    text = (app / 'template.yml').read_text(encoding='utf-8')
    for key in ('LifecycleConfiguration', 'RedrivePolicy', 'ScalingConfig', 'FunctionResponseTypes'):
        assert key not in text
