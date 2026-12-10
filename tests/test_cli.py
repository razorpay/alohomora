from __future__ import absolute_import
from click.testing import CliRunner
from razorpay.alohomora import cli as cli_module
from razorpay.alohomora.cli import cli
import io
import os
import stat
import unittest

try:
    from unittest import mock
except ImportError:
    import mock


class FakeSpell(object):
    """Stands in for Alohomora so no test talks to AWS."""
    calls = []

    def __init__(self, env, app, region):
        self.env, self.app, self.region = env, app, region

    def store(self, key, secret):
        FakeSpell.calls.append((self.env, self.app, self.region, key, secret))
        return 'secret saved'


class TestStore(unittest.TestCase):
    """The secret must never be a command-line argument."""

    def setUp(self):
        FakeSpell.calls = []
        patcher = mock.patch.object(cli_module, 'Alohomora', FakeSpell)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_secret_is_read_from_stdin(self):
        result = CliRunner().invoke(
            cli, ['store', 'birdie', 'db_password'], input='s3cret\n')

        assert 0 == result.exit_code, result.output
        assert [('prod', 'birdie', 'us-east-1', 'db_password', 's3cret')] \
            == FakeSpell.calls
        assert 's3cret' not in result.output

    def test_only_one_line_ending_is_dropped(self):
        CliRunner().invoke(
            cli, ['store', 'birdie', 'key'], input=' two\nlines \n\n')

        assert ' two\nlines \n' == FakeSpell.calls[0][4]

    def test_windows_line_ending_is_dropped(self):
        # CliRunner turns \r\n into \n itself, so feed read_secret directly
        with mock.patch.object(cli_module.sys, 'stdin',
                               io.StringIO(u's3cret\r\n', newline='')):
            assert 's3cret' == cli_module.read_secret()

    def test_closed_stdin_is_refused(self):
        with mock.patch.object(cli_module.sys, 'stdin', None):
            result = CliRunner().invoke(cli, ['store', 'birdie', 'key'])

        assert 0 != result.exit_code
        assert [] == FakeSpell.calls

    def test_argument_order_is_app_then_key(self):
        # As in 0.5.0 (store APP KEY SECRET), minus the secret
        CliRunner().invoke(
            cli, ['store', 'birdie', 'db_password'], input='s3cret\n')

        assert 'birdie' == FakeSpell.calls[0][1]
        assert 'db_password' == FakeSpell.calls[0][3]

    def test_secret_without_a_line_ending_is_kept_whole(self):
        CliRunner().invoke(cli, ['store', 'birdie', 'key'], input='s3cret')

        assert 's3cret' == FakeSpell.calls[0][4]

    def test_secret_on_the_command_line_is_refused(self):
        result = CliRunner().invoke(
            cli, ['store', 'birdie', 'db_password', 's3cret'])

        assert 0 != result.exit_code
        assert [] == FakeSpell.calls
        assert 'no longer accepted on the command line' in result.output
        assert 's3cret' not in result.output

    def test_empty_secret_is_refused(self):
        result = CliRunner().invoke(cli, ['store', 'birdie', 'key'], input='\n')

        assert 0 != result.exit_code
        assert [] == FakeSpell.calls

    def test_missing_app_is_refused(self):
        result = CliRunner().invoke(cli, ['store', 'key'], input='s3cret\n')

        assert 0 != result.exit_code
        assert [] == FakeSpell.calls

    def test_terminal_gets_a_hidden_prompt(self):
        with mock.patch.object(cli_module, 'stdin_is_tty', return_value=True):
            with mock.patch.object(cli_module.click, 'prompt',
                                   return_value='typed') as prompt:
                result = CliRunner().invoke(cli, ['store', 'birdie', 'key'])

        assert 0 == result.exit_code, result.output
        prompt.assert_called_once_with(
            'Secret', hide_input=True, confirmation_prompt=True)
        assert 'typed' == FakeSpell.calls[0][4]


class TestCastMode(unittest.TestCase):
    vault_file = 'tests/files/birdie'

    def setUp(self):
        self.old_umask = os.umask(0o000)

    def tearDown(self):
        os.umask(self.old_umask)

        if os.path.isfile(self.vault_file):
            os.remove(self.vault_file)

    def cast(self, *options):
        return CliRunner().invoke(
            cli, ['cast', '--app', 'birdie', '--mock', 'True'] + list(options)
            + ['tests/files/birdie.j2'])

    def mode(self):
        return stat.S_IMODE(os.stat(self.vault_file).st_mode)

    def test_default_mode_is_owner_only(self):
        result = self.cast()

        assert 0 == result.exit_code, result.output
        assert 0o600 == self.mode()

    def test_mode_option_is_octal(self):
        result = self.cast('--mode', '0640')

        assert 0 == result.exit_code, result.output
        assert 0o640 == self.mode()

    def test_mode_option_without_leading_zero(self):
        result = self.cast('--mode', '644')

        assert 0 == result.exit_code, result.output
        assert 0o644 == self.mode()

    def test_bad_mode_is_refused(self):
        for bad in ('rw', '999', '1777', '660', '602', '666', '777'):
            result = self.cast('--mode', bad)

            assert 0 != result.exit_code, bad
            assert not os.path.isfile(self.vault_file), bad
