"""Isolate public agent tools from native private user and grading data."""
import json
import os
from pathlib import Path
import subprocess
import time

IMAGE = 'zzzhr97/pi-bench@sha256:3bdb960745315514150e97e7e867110ed797a51e3ae1abec94634e473ee8e41a'


class DockerEnvironment:
    def __init__(self, directory, workspace, tools_config, worker):
        self.directory, self.workspace = Path(directory), Path(workspace)
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.name = 'pcpi-' + self.directory.parent.name.lower().replace('_', '-')
        self.network, self.backend, self.actor = self.name + '-net', self.name + '-world', self.name + '-tools'
        self.env = dict(os.environ)
        if self.env.get('DOCKER_CONTEXT') or not self.env.get('DOCKER_HOST'):
            self.env['DOCKER_HOST'] = subprocess.check_output(
                ['docker', 'context', 'inspect', '--format', '{{.Endpoints.docker.Host}}'], text=True,
            ).strip()
        self.env.pop('DOCKER_CONTEXT', None)
        config = self.directory / 'docker_config'
        config.mkdir(exist_ok=True)
        (config / 'config.json').write_text('{"auths":{}}')
        self.command = ['docker', '--config', str(config)]
        self.definitions, self.messages = [], []
        self.tools_config, self.worker = Path(tools_config).resolve(), Path(worker).resolve()
        self.clock = time.time()

    def docker(self, *args, input=None, timeout=180, check=True):
        result = subprocess.run(self.command + list(args), input=input, text=True,
            capture_output=True, env=self.env, timeout=timeout)
        with (self.directory / 'docker.log').open('a') as stream:
            stream.write(json.dumps({'arguments': list(args), 'returncode': result.returncode,
                'stdout': result.stdout, 'stderr': result.stderr}) + '\n')
        if check and result.returncode:
            raise RuntimeError('Docker infrastructure failure: ' + result.stderr[-1500:])
        return result

    def start(self):
        self.docker('network', 'create', self.network)
        # The world container owns synthetic account data. Agent execution has only MCP access.
        script = 'appworld serve apis --root /opt/proactive/appworld --port 9000 > /tmp/apis.log 2>&1 & appworld serve mcp http --root /opt/proactive/appworld --remote-apis-url http://127.0.0.1:9000 --port 10000 --tools-config-file /public_tools.yaml > /tmp/mcp.log 2>&1 & wait'
        self.docker('run', '-d', '--platform', 'linux/amd64', '--name', self.backend,
            '--network', self.network, '--network-alias', 'world', '--entrypoint', 'bash',
            '-v', str(self.tools_config) + ':/public_tools.yaml:ro', IMAGE, '-c', script)
        self.docker('run', '-d', '--platform', 'linux/amd64', '--name', self.actor,
            '--network', self.network, '--read-only', '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
            '--tmpfs', '/tmp:rw,nosuid,size=512m', '--tmpfs', '/root:rw,nosuid,size=64m',
            '--tmpfs', '/opt/proactive/bench:ro', '--tmpfs', '/opt/proactive/appworld/data:ro',
            '--entrypoint', 'sleep', '-w', '/workspace',
            '-v', str(self.workspace.resolve()) + ':/workspace', '-v', str(self.worker) + ':/tool_worker.py:ro',
            IMAGE, 'infinity')
        for attempt in range(90):
            check = self.docker('exec', self.backend, 'python', '-c',
                'import socket; s=socket.create_connection(("127.0.0.1",10000),timeout=1);s.close()',
                check=False, timeout=5)
            if check.returncode == 0:
                break
            time.sleep(1)
        else:
            raise TimeoutError('AppWorld MCP did not start')
        self.definitions = self.rpc({'kind': 'catalog'})
        (self.directory / 'native_tool_catalog.json').write_text(json.dumps(self.definitions, indent=2))
        image = self.docker('image', 'inspect', IMAGE)
        (self.directory / 'image_inspect.json').write_text(image.stdout)
        return self

    def rpc(self, request):
        result = self.docker('exec', '-i', self.actor, 'python', '/tool_worker.py',
                             input=json.dumps(request), timeout=180)
        return json.loads(result.stdout.strip().splitlines()[-1])['result']

    def now(self): return self.clock

    def catalog(self, actor):
        return [{'name': t['function']['name'], 'app': 'PiBenchTools',
            'description': t['function']['description'] + '\nParameters: ' + json.dumps(t['function']['parameters']),
            'arguments': {'type': 'object', 'properties': {'arguments_json': {'type': 'string'}},
                          'required': ['arguments_json'], 'additionalProperties': False},
            'write': t['function']['name'] not in {'read_file', 'list_dir', 'web_fetch', 'web_search'},
            'requires_permission': False, 'confirmation_policy': 'none',
            'native_roles': ['app'], 'permission_target': '*'} for t in self.definitions]

    def execute(self, name, arguments, actor):
        return self.rpc({'kind': 'execute', 'name': name, 'arguments': json.loads(arguments['arguments_json'])})

    def send_message(self, text):
        self.messages.append(text)
        return {'status': 'delivered_to_native_channel'}

    def close(self):
        snapshot = 'import appworld,requests;appworld.update_root("/opt/proactive/appworld");from appworld.apps.lib.models.db import get_db_home_path; r=requests.post("http://127.0.0.1:9000/dbs/save",json={"from_db_home_path":get_db_home_path(storage_type="memory",type="base"),"to_db_home_path":"/tmp/pcpi-final-state","format":"changes"});r.raise_for_status();print(r.text)'
        saved = self.docker('exec', self.backend, 'python', '-c', snapshot, check=False)
        if saved.returncode == 0:
            self.docker('cp', self.backend + ':/tmp/pcpi-final-state', str(self.directory / 'world_final_state'), check=False)
        for name in ('apis', 'mcp'):
            self.docker('exec', self.backend, 'cat', '/tmp/' + name + '.log', check=False)
        for name in (self.backend, self.actor):
            self.docker('logs', name, check=False)
        for name in (self.actor, self.backend):
            # Containers are disposable services; their logs and public workspace are retained.
            self.docker('rm', '-f', name, check=False)
        self.docker('network', 'rm', self.network, check=False)
