"""Compose public tool schemas without dangling local definition references."""
import copy


def inline_definitions(schema):
    """Resolve finite local JSON references before embedding a tool in a union."""
    root = copy.deepcopy(schema)

    def visit(value, stack=()):
        if isinstance(value, list):
            return [visit(item, stack) for item in value]
        if not isinstance(value, dict):
            return value
        if '$ref' in value:
            ref = value['$ref']
            if not ref.startswith('#/') or ref in stack:
                raise ValueError('Unsupported recursive or external tool schema reference: ' + ref)
            target = root
            for token in ref[2:].split('/'):
                target = target[token.replace('~1', '/').replace('~0', '~')]
            resolved = visit(target, (*stack, ref))
            return {**resolved, **visit({k: v for k, v in value.items() if k != '$ref'}, stack)}
        return {key: visit(item, stack) for key, item in value.items() if key not in {'$defs', 'definitions'}}

    return visit(root)
