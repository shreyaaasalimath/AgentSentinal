output "ecr_repositories" {
  value = { for k, r in aws_ecr_repository.images : k => r.repository_url }
}
output "db_endpoint" {
  value = aws_db_instance.postgres.address
}
output "app_secret_arn" {
  value       = aws_secretsmanager_secret.app.arn
  description = "Sync into the Kubernetes Secret named by appSecrets.existingSecret (e.g. with External Secrets Operator)"
}
output "db_secret_arn" {
  value = aws_secretsmanager_secret.db.arn
}
