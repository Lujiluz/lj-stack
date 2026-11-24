import sys

def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


PY = '"' + sys.executable + '"'


def py(code):
    """A layer command that runs a python snippet; behaves the same under sh and cmd.exe."""
    return f'{PY} -c "{code}"'


TRUE = py("pass")
FALSE = py("import sys;sys.exit(1)")
FILE_EXISTS_MAIN = py("import os,sys;sys.exit(0 if os.path.isfile('main.txt') else 1)")
CAT_LINT = py("import sys;s=open('lint.out').read();sys.stdout.write(s);sys.exit(1 if s else 0)")
COUNTER = py("import os;p=os.environ['LJS_COUNTER'];n=int(open(p).read()) if os.path.exists(p) else 0;"
             "open(p,'w').write(str(n+1));raise SystemExit(0 if n>=1 else 1)")
TMP_IS_DIR = py("import os,sys;sys.exit(0 if os.path.isdir(os.environ['LJS_TMP']) else 1)")
TMP_TOUCH = py("import os;t=os.environ['LJS_TMP'];print(t);open(os.path.join(t,'x'),'w').close()")


def touch(name):
    return py(f"open('{name}','w').close()")
