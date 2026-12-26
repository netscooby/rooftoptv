"""Application-neutral storage isolation and administrator exclusions.

This module and its installed parent directory must remain root-owned. It never
reads service-editable configuration and never creates or changes directories.
"""
import ast
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat

POLICY = '/etc/rooftoptv/recording-folders.json'
APPLICATION_BASES = ('/etc', '/opt', '/var/lib', '/var/www', '/srv/recordings')


def inside(path, root):
    return os.path.commonpath((path, root)) == root


def load_policy(path=None):
    path = Path(path or POLICY)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
    except FileNotFoundError:
        return {'locations': [], 'forbidden': []}
    with os.fdopen(fd) as source:
        info, parent = os.fstat(source.fileno()), path.parent.lstat()
        if not stat.S_ISREG(info.st_mode) or not stat.S_ISDIR(parent.st_mode):
            raise ValueError('Storage policy must be a protected regular file in a real directory')
        if os.name == 'posix' and (info.st_uid != 0 or parent.st_uid != 0 or (info.st_mode | parent.st_mode) & 0o022):
            raise ValueError('Storage policy and its parent must be root-owned and not group/other writable')
        policy = json.load(source)
    if not isinstance(policy, dict) or not isinstance(policy.get('locations', []), list) or not isinstance(policy.get('forbidden', []), list) or not isinstance(policy.get('application_exclusions', []), list):
        raise ValueError('Invalid administrator storage policy')
    if any(not isinstance(entry, dict) for entry in policy.get('locations', [])):
        raise ValueError('Storage approvals must be objects with absolute paths')
    for value in policy.get('forbidden', []) + policy.get('application_exclusions', []) + [x.get('path') for x in policy.get('locations', [])]:
        if not isinstance(value, str) or not os.path.isabs(value):
            raise ValueError('Storage policy paths must be absolute')
    return policy


def path_problem(candidate, policy=None, recording=True):
    """Deny shared roots, foreign application namespaces and explicit exclusions.

    Custom folders beneath shared application bases require a root-approved
    location. Explicit exclusions always win, even over an approved location.
    Ordinary dedicated custom folders elsewhere retain existing behavior.
    """
    resolved = os.path.realpath(candidate)
    try:
        if os.path.normcase(os.path.abspath(candidate)) != os.path.normcase(resolved):
            return 'application storage paths must not contain symbolic links'
        policy = load_policy() if policy is None else policy
        for value in policy.get('application_exclusions', []) + (policy.get('forbidden', []) if recording else []):
            excluded = os.path.realpath(value)
            if inside(resolved, excluded) or inside(excluded, resolved):
                return 'the path overlaps administrator-excluded data'
        approved = any(inside(resolved, os.path.abspath(entry['path'])) for entry in policy.get('locations', []))
        for base in APPLICATION_BASES:
            base = os.path.realpath(base)
            if inside(base, resolved):
                return 'a shared application root cannot be used as application data'
            if inside(resolved, base):
                namespace = os.path.relpath(resolved, base).split(os.sep)[0]
                if namespace != 'rooftoptv' and not approved:
                    return 'the path belongs to another application namespace; approve a dedicated location in the root-owned storage policy'
    except (OSError, ValueError, TypeError, KeyError) as error:
        return 'could not verify administrator storage policy: ' + str(error)
    return None


def inherited_exclusions(source):
    """Migrate previous installed guards without executing or naming old apps.

    The old backend represented excluded application/base combinations as literal
    loops. Read only those known functions via AST; never import installed code.
    Once migrated, the root-owned policy retains the resulting exclusions.
    """
    try:
        tree = ast.parse(Path(source).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return []
    roots = set()
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name not in ('prepare_recording_directory', 'recording_storage_problem'):
            continue
        for loop in ast.walk(fn):
            if not isinstance(loop, ast.For) or not isinstance(loop.target, ast.Name) or loop.target.id != 'app':
                continue
            try:
                apps = ast.literal_eval(loop.iter)
                if not isinstance(apps, (tuple, list)):
                    raise ValueError('Unsupported installed application guard')
                for child in ast.walk(loop):
                    if not isinstance(child, ast.For) or not isinstance(child.target, ast.Name) or child.target.id != 'base':
                        continue
                    bases = ast.literal_eval(child.iter)
                    for base in bases:
                        for app in apps:
                            if base in APPLICATION_BASES and isinstance(app, str) and re.fullmatch(r'[A-Za-z0-9_-]+', app):
                                roots.add(base + '/' + app)
            except (ValueError, TypeError, SyntaxError):
                continue
    return sorted(roots)


def inherited_installer_exclusions(source):
    """Read literal commonpath guards from an installed planner without importing it."""
    try:
        tree = ast.parse(Path(source).read_text(encoding='utf-8-sig'))
    except FileNotFoundError:
        return []
    roots = set()
    for fn in tree.body:
        if not isinstance(fn, ast.FunctionDef) or fn.name != 'plan':
            continue
        literals = {}
        for node in fn.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and
                    isinstance(node.targets[0], ast.Name) and isinstance(node.value, ast.Call) and
                    ast.unparse(node.value.func) == 'os.path.realpath' and len(node.value.args) == 1 and
                    isinstance(node.value.args[0], ast.Constant) and isinstance(node.value.args[0].value, str)):
                literals[node.targets[0].id] = node.value.args[0].value
            if not isinstance(node, ast.If) or not any(isinstance(child, ast.Raise) for child in node.body):
                continue
            test = node.test
            if (not isinstance(test, ast.Compare) or len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq) or
                    not isinstance(test.comparators[0], ast.Name) or not isinstance(test.left, ast.Call) or
                    ast.unparse(test.left.func) != 'os.path.commonpath' or len(test.left.args) != 1 or
                    not isinstance(test.left.args[0], (ast.Tuple, ast.List))):
                continue
            name = test.comparators[0].id
            if not any(isinstance(value, ast.Name) and value.id == name for value in test.left.args[0].elts):
                continue
            value = literals.get(name, '')
            if PurePosixPath(value).is_absolute() and any(value.startswith(base + '/') for base in APPLICATION_BASES):
                roots.add(value)
    return sorted(roots)
