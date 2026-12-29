"""Verify or restore compact research evidence without running a model."""
import argparse
import json
import sys
from pathlib import Path

REPO=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(REPO/'src'),str(REPO)]
from prospective_control.artifacts import verify,restore,seal_run


def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument('operation',choices=['verify','restore','seal'])
    parser.add_argument('--manifest',type=Path)
    parser.add_argument('--destination',type=Path)
    parser.add_argument('--path',action='append',help='Optional original repository-relative file to restore')
    parser.add_argument('--run',type=Path)
    args=parser.parse_args()
    if args.operation=='seal':
        if not args.run:parser.error('seal requires --run')
        print(json.dumps(seal_run(REPO,REPO/args.run),ensure_ascii=False));return
    if not args.manifest:parser.error('verify/restore requires --manifest')
    manifest=REPO/args.manifest
    if args.operation=='verify':print(json.dumps({'verified_files':len(verify(REPO,manifest)['files'])}))
    else:
        if not args.destination:parser.error('restore requires --destination')
        print(json.dumps({'restored_files':restore(REPO,manifest,args.destination,args.path)}))


if __name__=='__main__':main()
