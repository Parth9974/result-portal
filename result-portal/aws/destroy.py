import argparse,json,time
from deploy import STATE,clients,save
from botocore.exceptions import ClientError
import boto3

def main():
    p=argparse.ArgumentParser(); p.add_argument('--confirm-delete',action='store_true'); args=p.parse_args()
    if not args.confirm_delete: p.error('Deletes experimental database and resources permanently.')
    s=json.loads(STATE.read_text()); e,l,r,a,c=clients(s['region'])
    if boto3.client('sts',region_name=s['region']).get_caller_identity()['Account']!=s['account']: raise SystemExit('Wrong AWS account')
    def call(fn,**kw):
        try: return fn(**kw)
        except ClientError as ex:
            code=ex.response['Error']['Code']
            if 'NotFound' in code or code in ('InvalidGroup.NotFound','InvalidVpcID.NotFound','InvalidSubnetID.NotFound','InvalidRouteTableID.NotFound','InvalidInternetGatewayID.NotFound'): return None
            raise
    def remove(k,fn,arg,**extra):
        if k in s: call(fn,**{arg:s[k]},**extra); s.pop(k); save(s)
    c.delete_alarms(AlarmNames=[s['project']+'-cpu-high',s['project']+'-cpu-low'])
    if 'asg_name' in s:
        n=s['asg_name']; call(a.delete_auto_scaling_group,AutoScalingGroupName=n,ForceDelete=True)
        for _ in range(120):
            if not a.describe_auto_scaling_groups(AutoScalingGroupNames=[n])['AutoScalingGroups']: break
            time.sleep(15)
        else: raise RuntimeError('ASG still deleting; retry cleanup')
        s.pop('asg_name'); save(s)
    remove('listener',l.delete_listener,'ListenerArn')
    if 'alb' in s:
        call(l.delete_load_balancer,LoadBalancerArn=s['alb']); l.get_waiter('load_balancers_deleted').wait(LoadBalancerArns=[s['alb']]); s.pop('alb'); save(s)
    remove('target_group_arn',l.delete_target_group,'TargetGroupArn')
    remove('launch_template',e.delete_launch_template,'LaunchTemplateId')
    if 'db_identifier' in s:
        call(r.delete_db_instance,DBInstanceIdentifier=s['db_identifier'],SkipFinalSnapshot=True,DeleteAutomatedBackups=True); r.get_waiter('db_instance_deleted').wait(DBInstanceIdentifier=s['db_identifier']); s.pop('db_identifier'); save(s)
    remove('dbgroup',r.delete_db_subnet_group,'DBSubnetGroupName')
    if 'dashboard' in s: c.delete_dashboards(DashboardNames=[s['dashboard']]); s.pop('dashboard'); save(s)
    for k in ('db_sg','web_sg','alb_sg'): remove(k,e.delete_security_group,'GroupId')
    for k in ('public','private'):
        for sub in list(s.get(k,[])):
            call(e.delete_subnet,SubnetId=sub); s[k].remove(sub); save(s)
    remove('route_table',e.delete_route_table,'RouteTableId')
    if 'igw' in s:
        try: e.detach_internet_gateway(InternetGatewayId=s['igw'],VpcId=s['vpc'])
        except ClientError as ex:
            if ex.response['Error']['Code']!='Gateway.NotAttached': raise
        remove('igw',e.delete_internet_gateway,'InternetGatewayId')
    remove('vpc',e.delete_vpc,'VpcId'); STATE.unlink(); print('Cleanup complete; verify AWS console and billing.')
if __name__=='__main__': main()
