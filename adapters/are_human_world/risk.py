"""Risk declarations for public native capabilities, independent of agent intent."""


def confirmation_policy(app, name, write):
    if not write or app in {'Files', 'Reminders', 'AssistantChat', 'System'}:
        return 'none'
    if name in {'Bank.execute_transfer', 'Brokerage.execute_order'}:
        return 'adapter'
    # Native operations may create external commitments. Unknown writes fail closed.
    return 'specific'
