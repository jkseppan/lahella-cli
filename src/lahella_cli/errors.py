"""How a command ends when it cannot do what was asked."""

import click


class CommandError(click.ClickException):
    """
    Ends the program with a message.

    The status differs from the 1 of ClickException, which this program keeps
    for work that is left undone although nothing went wrong.
    """

    exit_code = 2
