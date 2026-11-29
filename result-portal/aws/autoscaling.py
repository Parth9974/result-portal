import argparse,json
import boto3
from deploy import STATE,STRATEGIES,configure
p=argparse.ArgumentParser(); p.add_argument('--strategy',required=True,choices=STRATEGIES); p.add_argument('--confirm-cost',action='store_true'); args=p.parse_args()
if not args.confirm_cost: p.error('Scaling changes cost; add --confirm-cost')
s=json.loads(STATE.read_text())
if boto3.client('sts',region_name=s['region']).get_caller_identity()['Account']!=s['account']: raise SystemExit('Wrong AWS account')
configure(s,args.strategy); print(json.dumps(s,indent=2))
