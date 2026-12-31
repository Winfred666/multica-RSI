from sop import FINISHED, Option, State, Workflow

workflow = Workflow(
    State('ready', 'Choose finish to end this run.', initial=True),
    Option('finish', 'Finish'),
    edges=(('ready', 'finish'), ('finish', FINISHED)),
)
