#!/usr/bin/env python

from __future__ import absolute_import
from credstash import createDdbTable, putSecretAction
from razorpay.alohomora import Alohomora
from razorpay.alohomora.alohomora import DEFAULT_FILE_MODE
import click
import sys


class FileMode(click.ParamType):
    """A file permission mode written in octal, such as 600 or 0640."""
    name = 'mode'

    def convert(self, value, param, ctx):
        if isinstance(value, int):
            return value

        try:
            mode = int(value, 8)
        except ValueError:
            self.fail('%s is not an octal file mode' % value, param, ctx)

        if mode < 0 or mode > 0o777:
            self.fail('%s is not between 000 and 777' % value, param, ctx)

        if mode & 0o022:
            self.fail('%s lets the group or everyone write to the file'
                      % value, param, ctx)

        return mode


def stdin_is_tty():
    return sys.stdin is not None and sys.stdin.isatty()


def read_secret():
    """The secret comes from a hidden prompt, or from stdin when it is piped.

    It is never taken from the command line: arguments show up in the process
    list and in shell history.
    """
    if stdin_is_tty():
        return click.prompt('Secret', hide_input=True,
                            confirmation_prompt=True)

    if sys.stdin is None:
        raise click.UsageError('No secret given: stdin is closed.')

    secret = sys.stdin.read()

    # echo and heredocs add one line ending that is not part of the secret
    if secret.endswith('\n'):
        secret = secret[:-1]
        if secret.endswith('\r'):
            secret = secret[:-1]

    return secret


@click.group()
def cli():
    """Alohomora is a secret distribution tool"""


@click.option('--region', default='us-east-1', help='AWS region')
@click.option('--env', default='prod',
              help='environment for the application, used for namespacing')
@click.argument('app')
@cli.command('create',
             short_help='Create a credstash database for an application')
def create(region, env, app):
    spell = Alohomora(env, app, region)
    spell.create_table()


@click.option('--region', default='us-east-1', help='AWS region')
@click.option('--env', default='prod',
              help='environment for the application, used for namespacing')
@click.argument('args', nargs=-1, metavar='APP KEY')
@cli.command('store', short_help='Store a secret for an application')
def store(region, env, args):
    """Store a secret for APP under KEY.

    The secret is asked for at a hidden prompt. To script it, pipe the secret
    on stdin: printf %s "$SECRET" | alohomora store APP KEY
    """
    if len(args) == 3:
        raise click.UsageError(
            'The secret is no longer accepted on the command line. '
            'Run "alohomora store APP KEY" and enter the secret at the '
            'prompt, or pipe it on stdin.')

    if len(args) != 2:
        raise click.UsageError('Expected APP and KEY.')

    app, key = args

    secret = read_secret()

    if secret == '':
        raise click.UsageError('The secret is empty.')

    spell = Alohomora(env, app, region)
    click.echo(spell.store(key, secret))


@click.option('--region', default='eu-west-1', help='AWS region')
@click.option('--app', help='application name, used for table name as well')
@click.option('--env', default='prod',
              help='environment for the application, used for namespacing')
@click.option('--output', default=None,
              help='Output file name of the vault file')
@click.option('--mock', default=False,
              help='To mock all calls to credstash.')
@click.option('--mode', type=FileMode(), default=DEFAULT_FILE_MODE,
              help='Permissions of the rendered files, in octal. '
                   'Default 600: only the user running alohomora can read '
                   'them. Group- or world-writable modes are refused.')
@click.argument('files', type=click.File('r', encoding='utf-8'), nargs=-1)
@cli.command('cast', short_help='Render a ansible jinja template file')
def cast(app, env, region, output, files, mock, mode):
    is_mock = False

    if isinstance(mock, bool):
        is_mock = mock
    elif isinstance(mock, basestring) and mock.lower() == "true":
        is_mock = True

    spell = Alohomora(env, app, region, mock=is_mock)
    for msg in spell.cast(*files, filename=output, mode=mode):
        click.echo(msg)


if __name__ == '__main__':
    cli()
