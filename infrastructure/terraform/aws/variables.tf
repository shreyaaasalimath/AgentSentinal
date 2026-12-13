variable "region" {
  type    = string
  default = "us-east-1"
}
variable "environment" {
  type    = string
  default = "staging"
}
variable "vpc_id" {
  type        = string
  description = "Existing VPC that hosts the Kubernetes cluster"
}
variable "private_subnet_ids" {
  type = list(string)
}
variable "allowed_security_group_ids" {
  type        = list(string)
  description = "Security groups of the cluster nodes allowed to reach PostgreSQL"
}
variable "db_instance_class" {
  type    = string
  default = "db.t4g.medium"
}
variable "db_storage_gb" {
  type    = number
  default = 50
}
variable "db_multi_az" {
  type    = bool
  default = true
}
