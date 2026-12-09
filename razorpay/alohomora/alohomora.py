from __future__ import with_statement
from __future__ import absolute_import
from jinja2 import Template
import json
import credstash
import click
import botocore.exceptions
import os
import re
import tempfile
from io import open

GLOBALS = {
    'alohomora_managed': "This file is managed by Alohomora",
}

# Rendered files hold secrets, so by default only the user that ran
# alohomora can read them.
DEFAULT_FILE_MODE = 0o600


def write_file(path, contents, mode=DEFAULT_FILE_MODE):
    """Write contents to path and leave the file with exactly this mode.

    The contents go to a new file beside the target, which is then moved into
    place. A reader never sees a half-written file, and someone who opened an
    older, looser copy cannot read the new secrets through it. A file that is
    replaced keeps its owner.
    """
    # A symlink keeps pointing at the same file, as it did before
    path = os.path.realpath(path)

    try:
        fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path),
                                        prefix='.alohomora.')
    except OSError:
        # The folder is not writable, so the file can only be updated in place
        return _write_in_place(path, contents, mode)

    try:
        with os.fdopen(fd, 'w') as f:
            _keep_owner(fd, path)
            # mkstemp makes the file owner-only; set the mode asked for
            os.fchmod(fd, mode)
            f.write(contents)
        os.rename(tmp_path, path)
    except BaseException:
        # Also on Ctrl-C: a half-written copy of the secrets must not stay
        os.remove(tmp_path)
        raise


def _keep_owner(fd, path):
    """Give the new file the owner of the file it is about to replace."""
    try:
        current = os.stat(path)
    except OSError:
        return

    new = os.fstat(fd)
    if (current.st_uid, current.st_gid) != (new.st_uid, new.st_gid):
        # Fails for anyone but root, and then nothing has been touched
        os.fchown(fd, current.st_uid, current.st_gid)


def _write_in_place(path, contents, mode):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT, mode)

    with os.fdopen(fd, 'w') as f:
        # Before the old contents go: if the mode cannot be set, the file is
        # left as it was. The umask can narrow the mode of a new file, and an
        # existing file keeps its old one, so it is always set here.
        os.fchmod(fd, mode)
        f.truncate(0)
        f.write(contents)


class MockStash(object):
    """Credstash mock class"""

    def listSecrets(self, table='credential-store',
                    region=credstash.DEFAULT_REGION):
        return {
            'alohomora_app_key': 'fake_app_key',
            'alohomora_db_password': 'fake_db_password',
            'alohomora_app_secret': 'fake_secret',
        }


class CredStash(object):
    """Actual Credstash class wrapper"""

    def listSecrets(self, table='credential-store',
                    region=credstash.DEFAULT_REGION):
        return credstash.getAllSecrets(
            table=table,
            region=region
        )


class Alohomora(object):
    """Alohomora unlocks secrets"""

    def __init__(self, env, app, region=credstash.DEFAULT_REGION, mock=False):
        self.env = self.canonical_env(env)
        self.app = self.canonical_app(app)
        self.failed_lookups = []
        if mock:
            self.stash = MockStash()
        else:
            self.stash = CredStash()
        self.region = region
        self.secrets = None

    def canonical_env(self, env):
        pattern = re.compile('^(\w+).*$')
        env = pattern.findall(env)[0]
        if env == 'Production':
            env = 'prod'
        return env.lower()

    def canonical_app(self, app):
        return app.lower()

    def cache_secrets(self):
        if self.secrets == None:
            self.secrets = self.stash.listSecrets(
                self.make_table_name(),
                region=self.region)

    def make_table_name(self):
        return "credstash-{self.env}-{self.app}".format(**locals())

    def create_table(self):
        credstash.createDdbTable(
            table=self.make_table_name(), region=self.region)

    def store(self, key, secret):
        msg = ''
        try:
            credstash.putSecret(table=self.make_table_name(),
                                region=self.region,
                                name=key,
                                secret=secret,
                                )
            msg = "secret saved"
        except Exception as e:
            if (e.response["Error"]["Code"]
                    == "ConditionalCheckFailedException"):
                msg = ("store command failed\n"
                       "Please try the command: credstash -r {0}"
                       " -t {1} put -a {2} -\n"
                       "and give the secret on stdin, not as an argument"
                       ).format(self.region, self.make_table_name(), key)
        finally:
            return msg

    def lookup(self, key):
        self.cache_secrets()
        if key in self.secrets:
            return self.secrets[key]
        else:
            self.failed_lookups.append(key)

    def __cast_one_file(self, file, context, filename=None,
                        mode=DEFAULT_FILE_MODE):
        self.validate_j2(file.name)

        if filename:
            vault_file = filename
        else:
            vault_file = file.name[0:-3]

        contents = file.read()

        # re-initialize the failed_lookups
        self.failed_lookups = []
        # This is the template variable
        t = Template(contents)
        t.globals=context
        contents = t.render()

        if self.failed_lookups:
            msg = "Lookup failed: {}".format(", ".join(self.failed_lookups))
            raise Exception(msg)

        if os.path.isfile(vault_file):
            """TODO: The file exists, we will output diff"""
            msg = vault_file + " updated"
        else:
            msg = vault_file + " created"

        write_file(vault_file, contents, mode)

        return msg

    def cast(self, *files, **kwargs):
        filename = kwargs.get('filename')
        mode = kwargs.get('mode', DEFAULT_FILE_MODE)
        if len(files) > 2 and filename:
            raise Exception('Output name given for multiple files')

        variables = GLOBALS
        variables['env'] = self.env
        variables['ENV'] = os.environ
        variables['lookup'] = self.lookup

        msgs = []

        # If a single j2 file is given and an output name,
        # Cast the j2 file with that output file name
        if len(files) == 1 and filename:
            file = files[0]
            msgs.append(self.__cast_one_file(
                file, variables, filename=filename, mode=mode))
        else:
            for file in files:
                msgs.append(self.__cast_one_file(file, variables, mode=mode))

        return msgs

    def validate_j2(self, file):
        if file[-3:] != '.j2':
            raise Exception('File must be a valid j2 template')

    def render(self, *files):
        return self.cast(*files)
