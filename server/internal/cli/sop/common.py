"""Issue attachments and comment publication for symbolic SoPs."""
from functools import cache
import json
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.request import Request, urlopen

MULTICA = os.environ.get('MULTICA_CLI_PATH') or 'multica'
CONFIG_KEY = 'featssship.config'
DELEGATION_KEY = 'featssship.delegation'


def run(*words, cwd=None, input=None):
    result = subprocess.run(words, cwd=cwd, input=input, text=True, capture_output=True)
    if result.returncode:
        raise ValueError(result.stderr.strip() or result.stdout.strip() or str(words))
    return result.stdout.strip()


def cli(*words, input=None):
    return json.loads(run(MULTICA, *words, '--output', 'json', input=input))


@cache
def agent_name(agent_id):
    try:
        return cli('agent', 'get', agent_id).get('name') or agent_id
    except ValueError:
        return agent_id


def config_ref(issue, key=CONFIG_KEY):
    value = issue.get('metadata', {}).get(key)
    return json.loads(value) if isinstance(value, str) else value


def link_config(issue_id, reference, key=CONFIG_KEY):
    cli('issue', 'metadata', 'set', issue_id, '--key', key,
        '--value', json.dumps(reference), '--type', 'string')


def request(path, data=None, content_type=None, *, with_headers=False):
    headers = {'Authorization': 'Bearer ' + os.environ['MULTICA_TOKEN'],
               'X-Workspace-ID': os.environ['MULTICA_WORKSPACE_ID']}
    if content_type:
        headers['Content-Type'] = content_type
    with urlopen(Request(os.environ['MULTICA_SERVER_URL'].rstrip('/') + path,
                         data=data, headers=headers), timeout=30) as response:
        body = json.load(response)
        return (body, response.headers) if with_headers else body


def comment(issue_id, content, parent=None, attachment_ids=()):
    body = {'content': content}
    if parent:
        body['parent_id'] = parent
    if attachment_ids:
        body['attachment_ids'] = list(attachment_ids)
    return request('/api/issues/' + issue_id + '/comments',
                   json.dumps(body, allow_nan=False).encode(), 'application/json')


def attachment(reference):
    if reference.get('attachment_id'):
        return request('/api/attachments/' + reference['attachment_id'])
    owner = cli('issue', 'get', reference['issue_id'])
    rows = [row for row in owner.get('attachments', []) if row['filename'] == reference['filename']]
    if not rows:
        raise ValueError('Configuration attachment is missing: ' + json.dumps(reference))
    row = max(rows, key=lambda row: (row.get('created_at', ''), row['id']))
    reference['attachment_id'] = row['id']
    return row


def download_config(reference, directory):
    row = attachment(reference)
    downloaded = json.loads(run(MULTICA, 'attachment', 'download', row['id'], '--output-dir', str(directory)))
    return Path(downloaded['path'])


def read_config(reference):
    with tempfile.TemporaryDirectory(prefix='.sop-', dir=Path.cwd()) as directory:
        return json.loads(download_config(reference, directory).read_text())


def upload_issue_file(reference, content, *flags):
    with tempfile.TemporaryDirectory(prefix='.sop-', dir=Path.cwd()) as directory:
        path = Path(directory) / Path(reference['filename']).name
        path.write_bytes(content.encode())
        return cli('attachment', 'upload', str(path), '--issue', reference['issue_id'], *flags)


def _publish_attachment(reference, row, parent, message):
    try:
        return comment(reference['issue_id'], message.strip() or '/note ' + reference['filename'], parent, (row['id'],))
    except Exception as error:
        raise ValueError('Resource uploaded as ' + row['id'] +
                         '. Check the attachment before retrying publication. ' + str(error)) from error


def write_config(reference, config, parent=None, message=''):
    row = upload_issue_file(reference, json.dumps(config, indent=2, allow_nan=False) + '\n')
    reference['attachment_id'] = row['id']
    return _publish_attachment(reference, row, parent, message)


def write_artifact(reference, content, parent=None, message=''):
    return _publish_attachment(reference, upload_issue_file(reference, content), parent, message)
