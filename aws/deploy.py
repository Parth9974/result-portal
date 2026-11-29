"""Deploy a dedicated, tagged experimental stack. Run from project root."""
import argparse, base64, json, os, secrets, string, re
from pathlib import Path
from datetime import datetime, timedelta, timezone
import boto3
ROOT=Path(__file__).resolve().parent
STATE=ROOT/'state.json'
STRATEGIES=['fixed_minimal','reactive','scheduled','over_provisioned','scheduled_reactive']
def save(s):
    tmp=STATE.with_suffix('.tmp'); tmp.write_text(json.dumps(s,indent=2)); tmp.replace(STATE)
def clients(region):
    return [boto3.client(x,region_name=region) for x in ('ec2','elbv2','rds','autoscaling','cloudwatch')]
def configure(s,strategy):
    _,_,_,a,c=clients(s['region']); n=s['asg_name']; p=s['project']; lo=s['baseline']; hi=s['ceiling']
    for x in a.describe_scheduled_actions(AutoScalingGroupName=n)['ScheduledUpdateGroupActions']:
        a.delete_scheduled_action(AutoScalingGroupName=n,ScheduledActionName=x['ScheduledActionName'])
    c.delete_alarms(AlarmNames=[p+'-cpu-high',p+'-cpu-low'])
    for x in a.describe_policies(AutoScalingGroupName=n)['ScalingPolicies']:
        a.delete_policy(AutoScalingGroupName=n,PolicyName=x['PolicyName'])
    minimum=hi if strategy=='over_provisioned' else lo; maximum=minimum if strategy.startswith('fixed') or strategy=='over_provisioned' else hi
    a.update_auto_scaling_group(AutoScalingGroupName=n,MinSize=minimum,MaxSize=maximum,DesiredCapacity=minimum)
    s.update(strategy=strategy,min_servers=minimum,max_servers=maximum,cpu_alarm_name='',release_time_utc='',release_time_ist=''); save(s)
    if strategy in ('reactive','scheduled_reactive'):
        for suffix,threshold,periods,step,bound,comparison in [('high',60,1,2,'MetricIntervalLowerBound','GreaterThanThreshold'),('low',25,5,-1,'MetricIntervalUpperBound','LessThanThreshold')]:
            arn=a.put_scaling_policy(AutoScalingGroupName=n,PolicyName=p+'-'+suffix,PolicyType='StepScaling',AdjustmentType='ChangeInCapacity',MetricAggregationType='Average',EstimatedInstanceWarmup=60,StepAdjustments=[{bound:0,'ScalingAdjustment':step}])['PolicyARN']
            c.put_metric_alarm(AlarmName=p+'-cpu-'+suffix,Namespace='AWS/EC2',MetricName='CPUUtilization',Dimensions=[{'Name':'AutoScalingGroupName','Value':n}],Statistic='Average',Period=60,EvaluationPeriods=periods,Threshold=threshold,ComparisonOperator=comparison,AlarmActions=[arn],TreatMissingData='notBreaching')
        s['cpu_alarm_name']=p+'-cpu-high'
    if strategy in ('scheduled','scheduled_reactive'):
        release=datetime.now(timezone.utc)+timedelta(minutes=20)
        for label,when,capacity in [('prewarm',release-timedelta(minutes=10),s['prewarm_servers']),('restore',release+timedelta(minutes=40),lo)]:
            a.put_scheduled_update_group_action(AutoScalingGroupName=n,ScheduledActionName=p+'-'+label,StartTime=when,MinSize=capacity,MaxSize=hi,DesiredCapacity=capacity)
        s['release_time_utc']=release.isoformat(); s['release_time_ist']=release.astimezone(timezone(timedelta(hours=5,minutes=30))).isoformat()
    save(s)
def deploy(args):
    if STATE.exists(): raise SystemExit('Existing state: use strategy or destroy first.')
    if not re.fullmatch(r'[a-z][a-z0-9-]{2,19}',args.project) or not re.fullmatch(r'https://github.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',args.repo): raise SystemExit('Invalid project name or public GitHub URL')
    password=os.environ.get('PORTAL_ADMIN_PASSWORD','')
    if not re.fullmatch('[A-Za-z0-9]{8,}',password): raise SystemExit('Set PORTAL_ADMIN_PASSWORD (8+ letters/digits).')
    if not 2<=args.minimum<=args.prewarm<=args.maximum<=10: raise SystemExit('Require 2 <= minimum <= prewarm <= maximum <= 10')
    e,l,r,a,c=clients(args.region); identity=boto3.client('sts',region_name=args.region).get_caller_identity(); p=args.project
    s=dict(region=args.region,account=identity['Account'],project=p,baseline=args.minimum,ceiling=args.maximum,prewarm_servers=args.prewarm,prewarm_lead_minutes=10,prewarm_hold_minutes=40,instance_type=args.instance_type,locust_url=''); save(s)
    def record(k,v): s[k]=v; save(s); return v
    def tags(name): return [{'Key':'Name','Value':p+'-'+name},{'Key':'PortalProject','Value':p}]
    def spec(kind,name): return [{'ResourceType':kind,'Tags':tags(name)}]
    v=record('vpc',e.create_vpc(CidrBlock='10.0.0.0/16',TagSpecifications=spec('vpc','vpc'))['Vpc']['VpcId']); e.get_waiter('vpc_available').wait(VpcIds=[v]); e.modify_vpc_attribute(VpcId=v,EnableDnsSupport={'Value':True}); e.modify_vpc_attribute(VpcId=v,EnableDnsHostnames={'Value':True})
    ig=record('igw',e.create_internet_gateway(TagSpecifications=spec('internet-gateway','igw'))['InternetGateway']['InternetGatewayId']); e.attach_internet_gateway(InternetGatewayId=ig,VpcId=v)
    rt=record('route_table',e.create_route_table(VpcId=v,TagSpecifications=spec('route-table','public'))['RouteTable']['RouteTableId']); e.create_route(RouteTableId=rt,DestinationCidrBlock='0.0.0.0/0',GatewayId=ig)
    zones=[z['ZoneName'] for z in e.describe_availability_zones(Filters=[{'Name':'state','Values':['available']}])['AvailabilityZones']][:2]
    for kind,offset in [('public',1),('private',11)]:
        record(kind,[])
        for i,z in enumerate(zones):
            sub=e.create_subnet(VpcId=v,CidrBlock=f'10.0.{offset+i}.0/24',AvailabilityZone=z,TagSpecifications=spec('subnet',kind+str(i)))['Subnet']['SubnetId']; record(kind,s[kind]+[sub]); e.get_waiter('subnet_available').wait(SubnetIds=[sub])
            if kind=='public': e.associate_route_table(RouteTableId=rt,SubnetId=sub)
    for name in ('alb','web','db'):
        record(name+'_sg',e.create_security_group(GroupName=p+'-'+name,Description='Portal '+name,VpcId=v,TagSpecifications=spec('security-group',name))['GroupId'])
    e.authorize_security_group_ingress(GroupId=s['alb_sg'],IpPermissions=[dict(IpProtocol='tcp',FromPort=80,ToPort=80,IpRanges=[{'CidrIp':'0.0.0.0/0'}])])
    for dest,src,port in [('web','alb',8000),('db','web',3306)]: e.authorize_security_group_ingress(GroupId=s[dest+'_sg'],IpPermissions=[dict(IpProtocol='tcp',FromPort=port,ToPort=port,UserIdGroupPairs=[{'GroupId':s[src+'_sg']}])])
    dbgroup=p+'-db-subnets'; r.create_db_subnet_group(DBSubnetGroupName=dbgroup,DBSubnetGroupDescription='Portal private subnets',SubnetIds=s['private'],Tags=tags('db-subnets')); record('dbgroup',dbgroup)
    dbpass=''.join(secrets.choice(string.ascii_letters+string.digits) for _ in range(28)); db=p+'-db'
    r.create_db_instance(DBInstanceIdentifier=db,DBInstanceClass=args.db_class,Engine='mysql',EngineVersion='8.0',AllocatedStorage=20,StorageType='gp3',DBName='results',MasterUsername='admin',MasterUserPassword=dbpass,DBSubnetGroupName=dbgroup,VpcSecurityGroupIds=[s['db_sg']],PubliclyAccessible=False,MultiAZ=False,BackupRetentionPeriod=0,StorageEncrypted=True,Tags=tags('db')); record('db_identifier',db)
    print('Waiting for RDS...',flush=True); r.get_waiter('db_instance_available').wait(DBInstanceIdentifier=db); host=r.describe_db_instances(DBInstanceIdentifier=db)['DBInstances'][0]['Endpoint']['Address']
    lb=l.create_load_balancer(Name=p+'-alb',Subnets=s['public'],SecurityGroups=[s['alb_sg']],Scheme='internet-facing',Type='application',Tags=tags('alb'))['LoadBalancers'][0]; record('alb',lb['LoadBalancerArn']); record('alb_arn_suffix',s['alb'].split('loadbalancer/')[1]); record('portal_url','http://'+lb['DNSName']); record('admin_url',s['portal_url']+'/admin'); l.get_waiter('load_balancer_available').wait(LoadBalancerArns=[s['alb']])
    tg=record('target_group_arn',l.create_target_group(Name=p+'-tg',Protocol='HTTP',Port=8000,VpcId=v,TargetType='instance',HealthCheckPath='/health',HealthCheckIntervalSeconds=10,HealthCheckTimeoutSeconds=5,HealthyThresholdCount=2,UnhealthyThresholdCount=3,Tags=tags('tg'))['TargetGroups'][0]['TargetGroupArn']); record('target_group_arn_suffix','targetgroup/'+tg.split('targetgroup/')[1]); l.modify_target_group_attributes(TargetGroupArn=tg,Attributes=[{'Key':'deregistration_delay.timeout_seconds','Value':'30'}]); record('listener',l.create_listener(LoadBalancerArn=s['alb'],Protocol='HTTP',Port=80,DefaultActions=[{'Type':'forward','TargetGroupArn':tg}])['Listeners'][0]['ListenerArn'])
    dash=p+'-dashboard'; record('dashboard_url',f'https://{args.region}.console.aws.amazon.com/cloudwatch/home?region={args.region}#dashboards:name={dash}'); record('dashboard',dash)
    n=p+'-asg'; widgets=[]
    for i,(ns,metric,dim,stat) in enumerate([('AWS/EC2','CPUUtilization',['AutoScalingGroupName',n],'Average'),('AWS/AutoScaling','GroupInServiceInstances',['AutoScalingGroupName',n],'Average'),('AWS/ApplicationELB','TargetResponseTime',['LoadBalancer',s['alb_arn_suffix']],'p95'),('AWS/ApplicationELB','RequestCount',['LoadBalancer',s['alb_arn_suffix']],'Sum'),('AWS/RDS','DatabaseConnections',['DBInstanceIdentifier',db],'Average'),('AWS/RDS','CPUUtilization',['DBInstanceIdentifier',db],'Average')]): widgets.append(dict(type='metric',x=(i%2)*12,y=(i//2)*6,width=12,height=6,properties=dict(metrics=[[ns,metric,*dim]],region=args.region,period=60,stat=stat,title=metric)))
    c.put_dashboard(DashboardName=dash,DashboardBody=json.dumps({'widgets':widgets}))
    ami=boto3.client('ssm',region_name=args.region).get_parameter(Name='/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64')['Parameter']['Value']
    script=(ROOT/'bootstrap.sh').read_text(); values=dict(repo_branch='main',repo_url=args.repo,db_password=dbpass,db_host=host,secret_key=secrets.token_hex(32),admin_password=password,cache_seconds='0',dashboard_url=s['dashboard_url'])
    for k,val in values.items(): script=script.replace('${'+k+'}',val)
    script=script.replace('ENVFILE\nchmod', 'PORTAL_REGION='+args.region+'\nPORTAL_ASG='+n+'\nPORTAL_TG='+tg+'\nPORTAL_ALB='+s['alb_arn_suffix']+'\nPORTAL_DB='+db+'\nENVFILE\nchmod')
    profile={'IamInstanceProfile':{'Name':args.instance_profile}} if args.instance_profile else {}
    lt=record('launch_template',e.create_launch_template(LaunchTemplateName=p+'-lt',LaunchTemplateData=dict(ImageId=ami,InstanceType=args.instance_type,UserData=base64.b64encode(script.encode()).decode(),Monitoring={'Enabled':True},MetadataOptions={'HttpTokens':'required'},NetworkInterfaces=[{'DeviceIndex':0,'AssociatePublicIpAddress':True,'Groups':[s['web_sg']]}],TagSpecifications=spec('instance','web'),**profile),TagSpecifications=spec('launch-template','lt'))['LaunchTemplate']['LaunchTemplateId'])
    a.create_auto_scaling_group(AutoScalingGroupName=n,LaunchTemplate={'LaunchTemplateId':lt,'Version':'1'},MinSize=args.minimum,MaxSize=args.maximum,DesiredCapacity=args.minimum,VPCZoneIdentifier=','.join(s['public']),TargetGroupARNs=[tg],HealthCheckType='ELB',HealthCheckGracePeriod=600,DefaultInstanceWarmup=60,Tags=[dict(Key='PortalProject',Value=p,PropagateAtLaunch=True)]); record('asg_name',n); a.enable_metrics_collection(AutoScalingGroupName=n,Granularity='1Minute'); configure(s,args.strategy); print(json.dumps(s,indent=2)); print('Wait for healthy targets before testing.')
def main():
    p=argparse.ArgumentParser(); p.add_argument('--repo',required=True); p.add_argument('--instance-profile'); p.add_argument('--region',default='us-east-1'); p.add_argument('--project',default='result-portal'); p.add_argument('--strategy',choices=STRATEGIES,default='fixed_minimal'); p.add_argument('--minimum',type=int,default=2); p.add_argument('--maximum',type=int,default=10); p.add_argument('--prewarm',type=int,default=8); p.add_argument('--instance-type',default='t3.micro'); p.add_argument('--db-class',default='db.t3.micro'); p.add_argument('--confirm-cost',action='store_true'); args=p.parse_args();
    if not args.confirm_cost: p.error('Deployment incurs AWS charges. Add --confirm-cost after reviewing costs.')
    deploy(args)
if __name__=='__main__': main()
