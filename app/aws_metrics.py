import os
from datetime import datetime,timedelta,timezone

def metrics():
    if not os.getenv('PORTAL_ASG'): return {'mode':'Local / monitoring not configured'}
    try:
        import boto3
        region=os.environ['PORTAL_REGION']; name=os.environ['PORTAL_ASG']; a=boto3.client('autoscaling',region_name=region); c=boto3.client('cloudwatch',region_name=region); l=boto3.client('elbv2',region_name=region)
        g=a.describe_auto_scaling_groups(AutoScalingGroupNames=[name])['AutoScalingGroups'][0]
        end=datetime.now(timezone.utc)
        def metric(ns,m,dim,val,stat='Average'):
            args={'ExtendedStatistics':[stat]} if stat=='p95' else {'Statistics':[stat]}
            points=c.get_metric_statistics(Namespace=ns,MetricName=m,Dimensions=[{'Name':dim,'Value':val}],StartTime=end-timedelta(minutes=10),EndTime=end,Period=60,**args)['Datapoints']
            if not points: return 'Unavailable'
            point=max(points,key=lambda x:x['Timestamp']); return round(point['ExtendedStatistics'][stat] if stat=='p95' else point[stat],3)
        health=l.describe_target_health(TargetGroupArn=os.environ['PORTAL_TG'])['TargetHealthDescriptions']
        return {'mode':'AWS · latest available metrics','Active instances':sum(i['LifecycleState']=='InService' for i in g['Instances']),'Desired capacity':g['DesiredCapacity'],'Healthy targets':sum(x['TargetHealth']['State']=='healthy' for x in health),'CPU (%)':metric('AWS/EC2','CPUUtilization','AutoScalingGroupName',name),'Requests/min':metric('AWS/ApplicationELB','RequestCount','LoadBalancer',os.environ['PORTAL_ALB'],'Sum'),'P95 target latency (s)':metric('AWS/ApplicationELB','TargetResponseTime','LoadBalancer',os.environ['PORTAL_ALB'],'p95'),'Database connections':metric('AWS/RDS','DatabaseConnections','DBInstanceIdentifier',os.environ['PORTAL_DB'])}
    except Exception:
        return {'mode':'AWS metrics unavailable — check IAM role, configuration and connectivity'}
