"""A release candidate advances only after the live regression suite passes."""
import subprocess
import sys

from sop import FINISHED, Option, State, Workflow


def verify(args, context):
    result = subprocess.run([sys.executable, 'tests/rsi/run.py'], text=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode:
        raise context['error']('regression_failed', result.stdout[-2000:],
                               'Fix the failure, then repeat the verify step.')


workflow = Workflow(
    State('ready', 'Run the live checks from the candidate checkout.', initial=True),
    Option('verify', 'Run the isolated RSI release suite.', verify),
    edges=(('ready', 'verify'), ('verify', FINISHED)),
)
