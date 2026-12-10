from __future__ import absolute_import
from razorpay.alohomora import Alohomora
from razorpay.alohomora import alohomora as module
import os
import stat
import shutil
import tempfile
import unittest

try:
    from unittest import mock
except ImportError:
    import mock


def mode_of(path):
    return stat.S_IMODE(os.stat(path).st_mode)


class TestRenderedFileMode(unittest.TestCase):
    """Rendered files hold secrets, so their permissions are set on purpose."""

    vault_file = 'tests/files/birdie'

    def setUp(self):
        # A loose umask, so a test passes only if alohomora sets the mode
        self.old_umask = os.umask(0o000)

    def tearDown(self):
        os.umask(self.old_umask)

        if os.path.isfile(self.vault_file):
            os.remove(self.vault_file)

    def cast(self, **kwargs):
        spell = Alohomora('prod', 'birdie', mock=True)

        with open('tests/files/birdie.j2') as f:
            spell.cast(f, **kwargs)

    def test_new_file_is_owner_only_by_default(self):
        self.cast()

        assert 0o600 == mode_of(self.vault_file)

    def test_existing_world_readable_file_is_tightened(self):
        with open(self.vault_file, 'w') as f:
            f.write('old')
        os.chmod(self.vault_file, 0o644)

        self.cast()

        assert 0o600 == mode_of(self.vault_file)
        with open(self.vault_file) as f:
            assert 'fake_app_key' in f.read()

    def test_mode_can_be_chosen(self):
        self.cast(mode=0o640)

        assert 0o640 == mode_of(self.vault_file)

    def test_strict_umask_does_not_narrow_a_chosen_mode(self):
        os.umask(0o077)

        self.cast(mode=0o640)

        assert 0o640 == mode_of(self.vault_file)

    def test_output_file_name_gets_the_mode_too(self):
        output = 'tests/files/env.birdie.vault'

        try:
            self.cast(filename=output)

            assert 0o600 == mode_of(output)
        finally:
            if os.path.isfile(output):
                os.remove(output)


class TestWriteFile(unittest.TestCase):
    def setUp(self):
        self.old_umask = os.umask(0o000)
        self.addCleanup(os.umask, self.old_umask)
        self.folder = tempfile.mkdtemp()
        self.addCleanup(self.restore_and_remove)
        self.path = os.path.join(self.folder, 'vault')

    def restore_and_remove(self):
        os.chmod(self.folder, 0o700)
        shutil.rmtree(self.folder)

    def write_old(self, mode=0o644):
        with open(self.path, 'w') as f:
            f.write('old')
        os.chmod(self.path, mode)

    def read(self, path=None):
        with open(path or self.path) as f:
            return f.read()

    def test_open_reader_of_the_old_file_does_not_see_the_new_secret(self):
        self.write_old()

        with open(self.path) as reader:
            module.write_file(self.path, 'new secret')

            assert 'old' == reader.read()

        assert 'new secret' == self.read()
        assert 0o600 == mode_of(self.path)

    def test_no_temporary_file_is_left_behind(self):
        module.write_file(self.path, 'new secret')

        assert ['vault'] == os.listdir(self.folder)

    def test_failed_write_keeps_the_old_file_and_cleans_up(self):
        self.write_old()

        with mock.patch.object(module.os, 'rename', side_effect=OSError):
            with self.assertRaises(OSError):
                module.write_file(self.path, 'new secret')

        assert 'old' == self.read()
        assert 0o644 == mode_of(self.path)
        assert ['vault'] == os.listdir(self.folder)

    def test_owner_that_cannot_be_kept_fails_and_keeps_the_old_file(self):
        self.write_old()
        mine = os.stat(self.path)
        theirs = mock.Mock(st_uid=mine.st_uid + 1, st_gid=mine.st_gid)

        with mock.patch.object(module.os, 'stat', return_value=theirs):
            with mock.patch.object(module.os, 'fchown',
                                   side_effect=OSError) as fchown:
                with self.assertRaises(OSError):
                    module.write_file(self.path, 'new secret')

        fchown.assert_called_once()
        assert 'old' == self.read()
        assert ['vault'] == os.listdir(self.folder)

    def test_owner_only_readable_mode_can_be_cast_twice(self):
        module.write_file(self.path, 'first', 0o400)
        module.write_file(self.path, 'second', 0o400)

        assert 'second' == self.read()
        assert 0o400 == mode_of(self.path)

    def test_symlink_stays_and_its_target_is_updated(self):
        target = os.path.join(self.folder, 'target')
        os.symlink(target, self.path)

        module.write_file(self.path, 'new secret')

        assert os.path.islink(self.path)
        assert 'new secret' == self.read(target)
        assert 0o600 == mode_of(target)

    def test_folder_that_is_not_writable_updates_the_file_in_place(self):
        self.write_old()
        os.chmod(self.folder, 0o500)

        module.write_file(self.path, 'new')

        assert 'new' == self.read()
        assert 0o600 == mode_of(self.path)

    def test_in_place_keeps_the_old_file_when_the_mode_cannot_be_set(self):
        self.write_old()
        os.chmod(self.folder, 0o500)

        with mock.patch.object(module.os, 'fchmod', side_effect=OSError):
            with self.assertRaises(OSError):
                module.write_file(self.path, 'new')

        assert 'old' == self.read()

    def test_interrupted_write_leaves_no_temporary_file(self):
        self.write_old()

        with mock.patch.object(module.os, 'rename',
                               side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                module.write_file(self.path, 'new secret')

        assert 'old' == self.read()
        assert ['vault'] == os.listdir(self.folder)

    def test_pre_created_file_keeps_its_group(self):
        groups = [g for g in os.getgroups() if g != os.getegid()]
        if not groups:
            self.skipTest('needs a second group')
        self.write_old()
        os.chown(self.path, -1, groups[0])

        module.write_file(self.path, 'new secret', 0o640)

        assert groups[0] == os.stat(self.path).st_gid
        assert 0o640 == mode_of(self.path)


class TestStoreHint(unittest.TestCase):
    def test_existing_key_hint_does_not_put_the_secret_in_an_argument(self):
        error = Exception()
        error.response = {
            'Error': {'Code': 'ConditionalCheckFailedException'}}

        with mock.patch.object(module.credstash, 'putSecret',
                               side_effect=error):
            msg = Alohomora('prod', 'birdie').store('db_password', 's3cret')

        assert 'put -a db_password -\n' in msg
        assert '[secret]' not in msg
        assert 's3cret' not in msg
