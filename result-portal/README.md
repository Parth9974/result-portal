# CloudScale — Python/Boto3 result portal

White-themed Flask portal, SQLite locally, RDS MySQL on AWS. Boto3 replaces Terraform. No real student data. HTTP-only academic prototype; do not use real credentials or records.

## Windows local setup (PowerShell, project root)
```
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cd app
python seed.py --count 5000
python app.py
```
Open http://127.0.0.1:5000. Admin at /admin/login (admin123 locally); publish results. Student roll/password 1024030001. Local mode needs no AWS account.

## AWS deployment
Start Learner Lab or use your own AWS account. Configure AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY and AWS_SESSION_TOKEN (temporary credentials) in the current PowerShell session. Verify with `aws sts get-caller-identity` if AWS CLI is installed. Never commit credentials. Push this project to a public GitHub repository on main (no state, secrets or database files). Run from project root:
```
$env:PORTAL_ADMIN_PASSWORD="ChooseStrongPassword123"
python aws/deploy.py --repo https://github.com/YOURNAME/YOURREPO --strategy reactive --confirm-cost
```
Use --minimum 2 --maximum 4 --prewarm 4 for smaller lab quotas. Deployment creates billable resources; set a budget alert in AWS first. Wait for ALB healthy targets. URLs are in aws/state.json. Do not delete this file until cleanup is complete. Use a unique --project prefix for a fresh stack. Do not run concurrently. Partial failures leave recorded resources for cleanup; inspect AWS console for any resources created before their IDs were saved. No automatic rollback or reconciliation.

Optional live admin metrics: pass --instance-profile EXISTING_PROFILE with read-only permissions for autoscaling:DescribeAutoScalingGroups, elasticloadbalancing:DescribeTargetHealth and cloudwatch:GetMetricStatistics. Deployment identity needs iam:PassRole for that profile. No AWS keys are embedded in the application. Without this profile, use CloudWatch console. Bootstrap contains generated database and application secrets in EC2 user data; restrict access to launch templates. Production should use Secrets Manager and HTTPS.

## Experiments
```
python aws/autoscaling.py --strategy fixed_minimal --confirm-cost
python aws/autoscaling.py --strategy reactive --confirm-cost
python aws/autoscaling.py --strategy scheduled --confirm-cost
python aws/autoscaling.py --strategy over_provisioned --confirm-cost
python aws/autoscaling.py --strategy scheduled_reactive --confirm-cost
```
Scheduled release is 20 minutes after configuration, prewarm 10 minutes before, restore 40 minutes after. Check state.json for UTC/IST. Wait for healthy baseline before each run; use identical workload and dataset. Run Locust from a separate machine: `locust -f loadtest/locustfile.py --host http://YOUR-ALB-DNS`. Distributed workers can be started manually using Locust --master and --worker --master-host HOST. Automated load generator provisioning and warm pool are not included in this rewrite. Start small and only test your own portal. Analysis scripts read aws/state.json; see each script --help. SLO p95 <500 ms and error rate <1%; no measured results supplied.

## Cleanup
```
python aws/destroy.py --confirm-delete
```
Deletes the experimental database without a snapshot. If cleanup fails, resolve the reported error and retry. Verify EC2, RDS, ALB, VPC and billing in console. Existing Terraform-created resources are not imported or deleted by these scripts; clean those up using the original Terraform state separately.

## Architecture and viva
VPC spans two AZs; public subnets contain ALB and EC2, private subnets contain Single-AZ RDS. ALB HTTP:80 forwards to Gunicorn:8000; RDS MySQL:3306 accepts only web security group. EC2 launch template bootstraps Flask from GitHub. ASG replaces unhealthy instances and scales horizontally. CloudWatch one-minute CPU alarms add 2 above 60%, remove 1 below 25% for five minutes. Scheduled scaling prepares capacity before a predictable burst. Signed Flask cookies share a secret across instances; RDS is shared. Locust measures user latency and errors; CloudWatch target latency is not identical to end-to-end latency. Single RDS can bottleneck the system. Boto3 is an imperative SDK; state.json tracks resource IDs for cleanup, unlike Terraform's declarative state engine.
