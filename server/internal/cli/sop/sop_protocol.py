"""Command parsing, callback instructions and agent-facing SOP responses."""

import argparse
import os
from pathlib import Path
import re
import shlex

RULES = {
    "identity": "Use --issue or MULTICA_ISSUE_ID inside the current workspace.",
    "state": "Each SOP owns one issue metadata key, sop.<skill-name>, containing serialized JSON.",
    "transitions": "Controller phases advance on callbacks; wrapper assertions can enter error or blocked; completion deletes only this SOP's metadata key.",
    "callbacks": "Choose a named option valid in the recorded state; init starts or resumes without an action.",
    "failure": "Assertion failures enter error; one repaired retry may recover or enter blocked. Reconcile external writes first.",
    "repair": "Add a reproducing regression fixture, repair minimally, retry once; stop if still failing.",
}
PATTERNS = (
    (r"(?i)permission denied|read-only file system", "Check access to the named path; preserve its contents."),
    (r"(?i)no such file|not found|command not found", "Correct the missing path or executable, then retry once."),
    (r"(?i)conflict|unmerged", "Resolve the reported conflict and rerun the same action once."),
    (r"(?i)timed? out|connection|rate limit", "Check connectivity or the stated rate-limit reset, then retry once."),
)


class SOPError(Exception):
    """Only public_message may be shared in an issue reply."""

    def __init__(self, code, message=None, hint=None, *, public_message=None):
        super().__init__(message if message is not None else public_message)
        self.code, self.hint = code, hint
        self.public_message = public_message


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise SOPError("invalid_input", message, "Use --help for JSON command guidance; correct the input.")


def arguments(argv, controller):
    parser = Parser(add_help=False, allow_abbrev=False)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("event", nargs="?", default="init")
    action.add_argument("--error")
    action.add_argument("--error-file", type=Path)
    action.add_argument("--help", action="store_true")
    controller.workflow.configure(parser)
    for flag in ('--issue', '--thread'):
        if flag not in parser._option_string_actions:
            parser.add_argument(flag)
    args, args_extra = parser.parse_known_args(argv)
    args.extra = args_extra
    return args


def runtime_command(skill):
    return ["multica", "sop", "run", skill]


def callback(skill, instruction, args=None):
    if args is None:
        return {"instruction": instruction}
    argv = [*runtime_command(skill), *args]
    return {"instruction": instruction, "command": shlex.join(argv)}


def validate_result(result, phase, workflow, args):
    next_phase = result['phase']
    accepted = result.get('accepted', True)
    if next_phase not in workflow.states and next_phase != workflow.FINISHED:
        raise ValueError('Controller returned an undeclared phase')
    if not isinstance(accepted, bool):
        raise ValueError('Controller accepted must be a boolean')
    if not accepted and next_phase != phase:
        raise ValueError('Rejected choices must preserve the phase')
    if args.event == 'init' and next_phase != phase and not workflow.is_finished(next_phase):
        raise ValueError('Only an accepted agent callback may advance the phase')


def redact(value):
    secrets = [v for k, v in os.environ.items() if len(v) >= 4 and re.search(r"(?i)token|password|secret|api.?key|credential", k)]

    def clean(item):
        if isinstance(item, dict):
            return {key: clean(part) for key, part in item.items()}
        if isinstance(item, list):
            return [clean(part) for part in item]
        if not isinstance(item, str):
            return item
        for secret in sorted(secrets, key=len, reverse=True):
            item = item.replace(secret, "[REDACTED]")
        item = re.sub(r"\b(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+|(?:mat|sk)_[A-Za-z0-9_-]+|sk-[A-Za-z0-9_-]+)", "[REDACTED]", item)
        item = re.sub(r"(?i)(authorization\s*:\s*(?:bearer|basic)\s+)\S+", r"\1[REDACTED]", item)
        return re.sub(r'''(?i)((?:password|token|secret|api[_-]?key)["']?\s*[:=]\s*)(?:\[REDACTED\]|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;}\]]+)''', r"\1[REDACTED]", item)

    return clean(value)


def exception_result(error, context):
    context['failure'] = error
    assertion_failure = isinstance(error, AssertionError) and bool(context.get('assertion'))
    hint = error.hint if isinstance(error, SOPError) else None
    if assertion_failure:
        hint = 'Correct the unmet live-state assertion without weakening it; reconcile writes and use the wrapper repair callback once.'
    hint = hint or next((hint for pattern, hint in PATTERNS if re.search(pattern, str(error))), None)
    code = "assertion_failed" if assertion_failure else error.code if isinstance(error, SOPError) else "controller_failure"
    detail = {"code": code, "type": type(error).__name__, "message": str(error),
              "hint": hint or "Create a reproducing regression fixture; repair the controller under its rules, then retry this call once. Stop if the repair still fails."}
    if hint is None or not isinstance(error, SOPError):
        detail["rules"] = RULES
        detail["workflow_rules"] = context.get("controller_rules", "Read controller.py; preserve the workflow contract.")
        detail["fixture_request"] = "Preserve the failing argv, relevant Multica IDs, and prior SOP metadata; add a failing local fixture before changing the script."
    writes = [command for command in context.get("commands", []) if command["write"]]
    write_attempted = bool(writes) or context.get('external_write_attempted', False)
    retry = context["argv"] if not isinstance(error, SOPError) and not write_attempted else []
    recovery = callback(context['skill'], detail["hint"], retry)
    if write_attempted:
        recovery["instruction"] += " A Multica write was attempted: inspect its live result before repeating it; resume to reconcile."
    result = {"ok": False, "status": context.get("prior_status"), "accepted": False, "finished": False,
              "state_changed": False, "error": redact(detail),
              "next_step": recovery, "external_write_attempted": write_attempted}
    return result


def agent_decision(output):
    return {key: output[key] for key in ('status', 'instruction', 'next_step', 'error', 'evidence', 'usage', 'attachment_id') if key in output}


def finished_instruction(controller):
    return (controller.SOP_NAME + ' SoP finished, directly and silently end this turn. '
            'Allow re-enter with initial command in SKILL.md next round.')


def response(result, *, reply_guidance=True):
    """Agent guidance for the current issue state."""
    if reply_guidance and 'this_round_reply_guidance' in result:
        return {'status': result['status'], 'instruction': result['this_round_reply_guidance']}
    step = result['next_step']
    instruction = step['instruction']
    if result['status'] == 'FINISHED':
        return {'status': result['status'], 'instruction': instruction}
    if result['status'] is not None:
        instruction = f'You are in SOP state "{result["status"]}". {instruction}'
    options = []
    if step.get('command'):
        options.append({'instruction': step.get('option_instruction') or step['instruction'],
                        'command': step['command']})
    options.extend(step.get('alternatives', []))
    output = {'status': result['status'], 'instruction': instruction, 'next_step': options}
    if result.get('error'):
        output['error'] = {key: result['error'][key] for key in ('code', 'message')}
    for key in ('evidence', 'usage', 'attachment_id'):
        value = result.get(key)
        if isinstance(value, dict):
            value = {k: v for k, v in value.items() if v not in (None, '', [], {})}
        if value not in (None, '', [], {}):
            output[key] = value
    return agent_decision(output)
