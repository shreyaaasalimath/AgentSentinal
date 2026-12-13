# AgentSentinel on AWS: the stateful pieces the Helm chart expects to exist.
# Creates ECR repositories, a private PostgreSQL 16 instance and the application secrets.
# Nothing here is applied by the build; `terraform apply` creates billable resources in YOUR account.

terraform {
  required_version = ">= 1.6"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 5.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
}

provider "aws" {
  region = var.region
  default_tags { tags = { app = "agentsentinel", env = var.environment } }
}

locals {
  name = "agentsentinel-${var.environment}"
}

resource "aws_ecr_repository" "images" {
  for_each             = toset(["agentsentinel-python", "agentsentinel-gateway", "agentsentinel-web"])
  name                 = each.key
  image_tag_mutability = "IMMUTABLE"
  image_scanning_configuration { scan_on_push = true }
  encryption_configuration { encryption_type = "KMS" }
}

resource "aws_security_group" "db" {
  name        = "${local.name}-db"
  description = "PostgreSQL for AgentSentinel; reachable only from the cluster"
  vpc_id      = var.vpc_id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = var.allowed_security_group_ids
  }
}

resource "aws_db_subnet_group" "db" {
  name       = local.name
  subnet_ids = var.private_subnet_ids
}

resource "random_password" "db" {
  length  = 32
  special = false
}

resource "aws_db_instance" "postgres" {
  identifier                   = local.name
  engine                       = "postgres"
  engine_version               = "16"
  instance_class               = var.db_instance_class
  allocated_storage            = var.db_storage_gb
  storage_encrypted            = true
  db_name                      = "agentsentinel"
  username                     = "agentsentinel"
  password                     = random_password.db.result
  db_subnet_group_name         = aws_db_subnet_group.db.name
  vpc_security_group_ids       = [aws_security_group.db.id]
  multi_az                     = var.db_multi_az
  backup_retention_period      = 14
  deletion_protection          = true
  publicly_accessible          = false
  performance_insights_enabled = true
  skip_final_snapshot          = false
  final_snapshot_identifier    = "${local.name}-final"
}

resource "random_password" "app" {
  for_each = toset(["secret_key", "gateway_hmac_key", "webhook_secret", "agent_secret_pepper"])
  length   = 48
  special  = false
}

resource "aws_secretsmanager_secret" "app" {
  name = "${local.name}/app"
}

resource "aws_secretsmanager_secret_version" "app" {
  secret_id     = aws_secretsmanager_secret.app.id
  secret_string = jsonencode({ for k, v in random_password.app : k => v.result })
}

resource "aws_secretsmanager_secret" "db" {
  name = "${local.name}/db"
}

resource "aws_secretsmanager_secret_version" "db" {
  secret_id = aws_secretsmanager_secret.db.id
  secret_string = jsonencode({
    url = "postgresql+psycopg://agentsentinel:${random_password.db.result}@${aws_db_instance.postgres.address}:5432/agentsentinel?sslmode=require"
  })
}
