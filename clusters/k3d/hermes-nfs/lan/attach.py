"""Run in the Colima guest. Only move the reserved QA adapter into the pinned node."""
import json,os,select,subprocess,sys
from pathlib import Path
sys.path.insert(0,'/usr/local/lib/forge-step')
from qa_node import identity

mac='52:55:55:f6:c9:39'
nic='qalan0'
pid,pin=identity()
fd=os.pidfd_open(pid)
poll=select.poll()
poll.register(fd,select.POLLIN)
def run(*args,node=True,data=None):
    if poll.poll(0):
        raise RuntimeError('QA exited')
    cmd=(['nsenter','-t',str(pid),'-n','--'] if node else [])+list(args)
    return subprocess.run(cmd,check=True,text=True,input=data,stdout=subprocess.PIPE,timeout=12).stdout
def find(node):
    return [i['ifname'] for i in json.loads(run('ip','-j','link',node=node)) if i.get('address')==mac]
if not find(True):
    name,=find(False)
    if name in ('eth0','nfsbridge0') or identity()!=(pid,pin):
        sys.exit('unexpected bridge or node')
    run('ip','link','set',name,'down',node=False)
    run('ip','link','set',name,'netns',str(pid),'name',nic,node=False)
if find(True)!=[nic]:
    sys.exit('wrong adapter')
rules=Path(__file__).with_name('ingress.nft').read_text()
if 'table inet forge_qa_lan' in run('nft','list','tables').splitlines():
    rules='delete table inet forge_qa_lan\n'+rules
run('nft','-f','-',data=rules)
run('sysctl','-qw','net.ipv6.conf.qalan0.disable_ipv6=1','net.ipv4.conf.qalan0.arp_ignore=1','net.ipv4.conf.qalan0.arp_announce=2')
addrs=[a for row in json.loads(run('ip','-j','-4','addr','show','dev',nic)) for a in row['addr_info']]
if not addrs:
    run('ip','link','set',nic,'up')
    for addr in ['192.168.1.91','192.168.1.230']:
        run('arping','-D','-c','3','-w','4','-I',nic,addr)
    run('ip','addr','add','192.168.1.91/24','dev',nic)
elif [(a['local'],a['prefixlen']) for a in addrs]!=[('192.168.1.91',24)]:
    sys.exit('foreign address')
if 'dev eth0' not in run('ip','-4','route','show','default'):
    sys.exit('unexpected QA default route')
print('QA adapter verified',pin,flush=True)
poll.poll()
