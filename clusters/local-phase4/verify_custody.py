from pathlib import Path
from tempfile import TemporaryDirectory
import pexpect, subprocess as sp, secrets
script=Path(__file__).resolve().with_name('custody.sh')
with TemporaryDirectory() as td:
 p=Path(td)
 for n in 'abcd': (p/n).mkdir()
 def run(*args,data=None):
  return sp.check_output(args,cwd=p,stderr=sp.DEVNULL,input=data)
 def identity(n):
  run("age-keygen","-o",n)
  return run("age-keygen","-y",n).decode().strip()
 pw=secrets.token_hex(24)
 proc=pexpect.spawn('bash',[str(script),'dev',*[str(p/n) for n in 'abcd'],identity('root.agekey'),identity('issue.agekey')],cwd=td,encoding='utf-8',timeout=10)
 while True:
  x=proc.expect(['(?i)pass phrase[^:]*:',pexpect.EOF])
  if x:break
  proc.sendline(pw)
 proc.close()
 assert proc.exitstatus==0,proc.exitstatus
 for n in 'abcd':
  kind='root' if n in 'ab' else 'signer'
  archive=run('age','-d','-i','root.agekey' if kind=='root' else 'issue.agekey',n+'/dev-v2.age')
  match='root' if kind=='root' else 'issuer'
  for ext in ['key','pem']:
   path=kind+'/'+match+'.'+ext
   assert run('tar','-xOf','-',path,data=archive)==(p/'dev-v2'/path).read_bytes()
  assert ('root/root.key' in run('tar','tf','-',data=archive).decode())==(kind=='root')
 print('Disposable CA chain and four encrypted archive recoveries passed')
