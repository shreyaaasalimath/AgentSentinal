# Terraform (AWS)

Creates the stateful prerequisites for the Helm chart in an existing VPC: three ECR repositories, an encrypted
Multi-AZ PostgreSQL 16 instance (private, deletion-protected) and Secrets Manager entries for the database URL and
application keys. The Kubernetes cluster itself, ingress and External Secrets wiring are expected to exist already.

```
terraform init
terraform plan -var vpc_id=vpc-... -var 'private_subnet_ids=["subnet-a","subnet-b"]' -var 'allowed_security_group_ids=["sg-..."]'
```

Status: `terraform fmt` clean. It has not been applied or planned against a real AWS account in this build.
`apply` creates billable resources in your account.
