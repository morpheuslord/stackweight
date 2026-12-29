# What is missing

What Stackweight has no price for, and what it is known to get wrong. The [benchmarks](index.md) measure how close the
rest comes. The part about prices is made from the catalog by a command, and a test fails when it is out of date. The
other parts were checked on 29 December 2026 against the code of that day.

What has no price is never shown as $0. In an estimate it stands under "Not priced", with the reason, and the total leaves
it out. The one exception is named below: charges that are left out until you give a figure.

## Prices

- **Not known** is a resource type that the catalog has never heard of. The estimate shows it with the reason
  `no_cost_model`. Add its cost under `services` in the [load definitions](../definitions.md), or
  [add the type to the catalog](../catalog/CONTRIBUTING-CATALOG.md).
- **Known, but without a price** is a type whose price is not in the provider's public list, or can't be told from the code.
  The estimate says why and what to add.
- **Figure worked out** is a charge by use for which nobody gave the use. It is
  [worked out](../getting-started/estimate.md#figures-nobody-gave) from the stack, with a range and a reason. Where the code
  leaves open what the rule needs, the figure is asked for after all.
- **Left out until you give a figure** is a charge that no setting in the code causes, such as reads by a second kind of reader or
  storage beyond what is included. Where the resource has other lines, nothing in the estimate mentions it, so look at the
  list for the types that you use. A test checks that a resource with nothing else to show asks for the figure or says why
  it is free, and that a charge which a setting switches on is worked out, apart from eight that the test names.
- **Never compared** is a price filter that nobody has held against a row of the provider's list. If its names are
  wrong, the charge shows as not priced, because no such price is found. It is never $0 for that reason.

<!-- Made by `stackweight catalog missing`. Do not edit up to the end mark. -->

| | AWS | Azure | Google Cloud |
| --- | ---: | ---: | ---: |
| Resource types of the Terraform provider | 1,769 | 1,115 | 1,571 |
| Not known: shown as not priced | 112 | 1 | 81 |
| Known, but without a price | 20 | 86 | 37 |
| No price for some settings | 29 | 20 | 22 |
| Charges in the catalog | 874 | 427 | 486 |
| Billed by use, figure worked out | 412 | 123 | 189 |
| Billed by use, figure asked for | 0 | 0 | 0 |
| Left out until you give a figure | 106 | 16 | 30 |
| Price filters never compared with a real price row | 0 | 26 | 37 |

### AWS

Compared with the documentation of `hashicorp/aws` of 2026-12-23, after version 6.75.0.

??? note "Types that are not known: 112"

    `aws_accountaccess_application`, `aws_accountaccess_entitlement`, `aws_chimesdkmediapipelines_media_insights_pipeline_configuration`, `aws_chimesdkvoice_voice_profile_domain`, `aws_cloudfront_anycast_ip_list`, `aws_cloudfront_connection_function`, `aws_cloudfront_distribution_tenant`, `aws_cloudfront_key_value_store`, `aws_cloudwatch_event_endpoint`, `aws_cloudwatch_otel_enrichment`, `aws_cloudwatchomni_access_grant`, `aws_cloudwatchomni_access_profile`, `aws_cloudwatchomni_alert`, `aws_cloudwatchomni_dashboard`, `aws_cloudwatchomni_domain`, `aws_cloudwatchomni_organization_access_grant`, `aws_cloudwatchomni_organization_domain`, `aws_cloudwatchomni_space`, `aws_cloudwatchomni_view`, `aws_codecatalyst_dev_environment`, `aws_codecatalyst_project`, `aws_continuum_collector`, `aws_continuum_integration`, `aws_datazone_environment`, `aws_devicefarm_instance_profile`, `aws_devopsagent_asset`, `aws_devopsagent_asset_file`, `aws_dsql_stream`, `aws_dx_hosted_connection`, `aws_dx_lag`, `aws_dynamodb_global_table`, `aws_ec2_secondary_network`, `aws_ec2_transit_gateway_metering_policy`, `aws_ecs_daemon`, `aws_elasticsearch_vpc_endpoint`, `aws_evidently_launch`, `aws_finspace_kx_cluster`, `aws_finspace_kx_database`, `aws_finspace_kx_dataview`, `aws_finspace_kx_environment`, `aws_finspace_kx_scaling_group`, `aws_finspace_kx_user`, `aws_finspace_kx_volume`, `aws_glue_ml_transform`, `aws_imagebuilder_image`, `aws_lambdacore_network_connector`, `aws_lambdaweb_function_endpoint`, `aws_lambdaweb_function_revision`, `aws_lambdaweb_resource_policy`, `aws_mailmanager_relay`, `aws_mailmanager_rule_set`, `aws_mailmanager_traffic_policy`, `aws_media_packagev2_channel_group`, `aws_medialive_input`, `aws_medialive_multiplex`, `aws_medialive_multiplex_program`, `aws_neptune_global_cluster`, `aws_networkfirewall_container_association`, `aws_networkflowmonitor_monitor`, `aws_networkmonitor_monitor`, `aws_networkmonitor_probe`, `aws_networksecuritymanager_admin_account`, `aws_networksecuritymanager_deployment`, `aws_networksecuritymanager_policy`, `aws_networksecuritymanager_rule`, `aws_networksecuritymanager_scope`, `aws_networksecuritymanager_template`, `aws_observabilityadmin_telemetry_pipeline`, `aws_odb_autonomous_database`, `aws_odb_autonomous_database_secrets_manager_integration`, `aws_odb_cloud_autonomous_vm_cluster`, `aws_odb_cloud_exadata_infrastructure`, `aws_odb_cloud_vm_cluster`, `aws_odb_iam_role_association`, `aws_odb_network`, `aws_odb_network_peering_connection`, `aws_opensearch_vpc_endpoint`, `aws_outposts_capacity_task`, `aws_pinpoint_app`, `aws_pinpointsmsvoicev2_phone_number`, `aws_pinpointsmsvoicev2_sender_id`, `aws_pricingplanmanager_subscription`, `aws_prometheus_anomaly_detector`, `aws_qldb_ledger`, `aws_qldb_stream`, `aws_quicksight_account_subscription`, `aws_rds_cluster_activity_stream`, `aws_rds_integration`, `aws_redshift_endpoint_access`, `aws_rekognition_stream_processor`, `aws_resiliencehubv2_assertion`, `aws_resiliencehubv2_input_source`, `aws_resiliencehubv2_policy`, `aws_resiliencehubv2_service`, `aws_resiliencehubv2_service_function`, `aws_resiliencehubv2_system`, `aws_resiliencehubv2_user_journey`, `aws_s3control_access_grants_instance`, `aws_s3control_bucket`, `aws_s3control_object_lambda_access_point`, `aws_s3files_access_point`, `aws_s3outposts_endpoint`, `aws_sagemaker_mlflow_app`, `aws_sagemaker_model_card_export_job`, `aws_sagemaker_pipeline`, `aws_sns_sms_preferences`, `aws_ssmincidents_replication_set`, `aws_transcribe_language_model`, `aws_transfer_agreement`, `aws_verifiedaccess_instance`, `aws_vpc_network_performance_metric_subscription`, `aws_vpclattice_resource_configuration`

??? note "Types without a price, and what to add: 20"

    | Type | Why, and what to do |
    | --- | --- |
    | `aws_bedrock_evaluation_job` | A job with people as judges costs a price for each task they finish, plus the tokens of the models, and the price list holds neither the price nor the size of the job; add its cost as an outside service |
    | `aws_bedrock_evaluation_job` | The scores cost nothing, but the tokens of the models that answer and judge are billed; add them as an outside service |
    | `aws_bedrockagentcore_registry` | This form of the registry stopped working on 17 September 2026; use aws_agentregistry_registry, which has a price |
    | `aws_ec2_capacity_block_reservation`, `aws_elasticache_reserved_cache_node`, `aws_rds_reserved_instance` | What it costs depends on the offer that is bought, which the code names only by its id; look the offer up and add its cost as an outside service |
    | `aws_ec2_fleet` | The fleet chooses among several instance types when it starts; describe the usual mix as aws_instance resources |
    | `aws_ecs_task_set` | The tasks are counted on aws_ecs_service; add the extra tasks a deployment runs beside the old set by raising the service count |
    | `aws_elastictranscoder_pipeline` | AWS has ended Elastic Transcoder; use MediaConvert instead |
    | `aws_kinesis_analytics_application` | AWS has ended Kinesis Data Analytics for SQL, on 27 January 2026; move the application to aws_kinesisanalyticsv2_application, which has a price |
    | `aws_lambda_capacity_provider` | Lambda chooses how many instances run and of which type; describe the usual fleet as aws_instance resources and add the 15 percent management fee |
    | `aws_lex_bot` | AWS ended Amazon Lex V1 on 15 September 2025; use aws_lexv2models_bot, which has a price |
    | `aws_media_store_container` | AWS has ended Elemental MediaStore, as its provider page says; keep the files in S3 or use MediaPackage |
    | `aws_medialive_channel` | A running channel is billed by the hour for each input and output, by codec, size, bit rate and frame rate, with hundreds of prices; look its inputs and outputs up on the MediaLive page and add the hours as an outside service |
    | `aws_route53domains_domain`, `aws_route53domains_registered_domain` | A domain has a yearly fee that depends on its ending; add a twelfth of it under services in the load definitions |
    | `aws_savingsplans_savings_plan` | A savings plan is a promise to spend, not a charge of its own; set its share and discount under commitments in the project settings |
    | `aws_spot_fleet_request` | Spot prices change with demand and are not published in the price list; add your average Spot price as an outside service |
    | `aws_spot_instance_request` | The Spot price changes all day and is not in the price list; replace the type with an on-demand instance in a scenario to see the most it can cost |
    | `aws_workspaces_pool` | The price of an hour depends on the bundle, which the code names only by its id; look up the bundle and add the pool's hours, the hours its desktops wait and the fee for each user as an outside service |
    | `aws_workspaces_workspace` | The monthly price depends on the bundle, which the code names only by its id; look up the bundle and add the price as an outside service |

??? note "Settings without a price, in 29 other types"

    | Type | Why, and what to do |
    | --- | --- |
    | `aws_autoscaling_group` | The group runs on Spot capacity, whose price changes all day and is not in the price list; set an on-demand instance type in a scenario to see the most it can cost |
    | `aws_autoscaling_group` | Part of the group runs on Spot capacity (instances_distribution), whose price changes all day and is not in the price list; only its on-demand instances are priced |
    | `aws_batch_compute_environment` | AWS picks the instance (Spot capacity or a whole instance family), so there is no one price; name one instance size in a scenario to price it |
    | `aws_bedrock_custom_model` | The price list has no storage price for a custom version of this model; add the monthly price as an outside service |
    | `aws_bedrock_model_invocation_job` | The price of a token in a batch depends on the model, and this one is not in the catalog's list; add the job's cost as an outside service |
    | `aws_bedrock_provisioned_model_throughput` | The price of a model unit depends on the model, and the price list has none for this one or the code does not say on which model a custom model is built; add your hourly price as an outside service |
    | `aws_bedrockagent_agent` | The price of a token depends on the model, and this one is not in the catalog's list; add the model as an outside service with your price per request |
    | `aws_bedrockagent_knowledge_base` | The embedding model reads every document once and every question, and its price depends on the model; add its tokens as an outside service |
    | `aws_bedrockagentcore_online_evaluation_config` | Each evaluation also has a small price per task that the price list does not hold; add it as an outside service |
    | `aws_cloud9_environment_ec2` | The environment's machine has a disk that Cloud9 makes, whose size the code does not show; add it as an outside service |
    | `aws_cloudfront_multitenant_distribution` | What CloudFront charges for the tenants is not in the price list; add it as an outside service with the price from the CloudFront page |
    | `aws_codebuild_fleet` | CodeBuild chooses the machine from the processors, memory and disk asked for, and its price from the machine; use a compute type or an instance type, or add the cost as an outside service |
    | `aws_codebuild_fleet` | The price list has no price for a reserved Mac; add its cost as an outside service |
    | `aws_drs_replication_configuration_template` | The replication machines, disks and snapshots of the staging area are billed as EC2 and EBS, by the size of the disks that are copied; add them as an outside service |
    | `aws_dynamodb_table` | Only the first five global secondary indexes are priced; the others are missing from this estimate |
    | `aws_ecs_express_gateway_service` | The load balancer in front is made by ECS and may be shared with other Express services, which the code does not show; add its cost as an outside service |
    | `aws_ecs_service` | Tasks run on Fargate Spot, whose price changes and is not in the price list; only the tasks on FARGATE are priced |
    | `aws_eks_node_group` | The node group runs on Spot capacity, whose price changes all day and is not in the price list; set capacity_type to ON_DEMAND in a scenario to see the most it can cost |
    | `aws_elastic_beanstalk_environment` | The environment starts instances but its settings name no InstanceType; add the setting to price them |
    | `aws_emr_cluster` | AWS picks the instances of a fleet as it starts, so there is no one price; use instance groups in a scenario to price it |
    | `aws_emr_instance_fleet` | EMR picks among the types of the fleet as it starts, so there is no one price; list one type, or add the fleet's cost as an outside service |
    | `aws_emr_instance_fleet` | The price of spot instances changes from hour to hour and is not in the price list; add what you expect to pay as an outside service |
    | `aws_gamelift_fleet` | The price of a Spot fleet changes through the day and is in no price list; add your average price as an outside service |
    | `aws_gamelift_game_server_group` | The group runs on Spot Instances, and both their price and the fee on top follow the Spot price of each hour, which is in no price list; add your average cost as an outside service |
    | `aws_instance` | AWS also charges a fee of 2 dollars an hour, once for each region with dedicated instances (about 1,460 dollars a month); add it once as an outside service with a price of your own |
    | `aws_msk_cluster` | The size of the brokers' disks is not set in the code; set volume_size under ebs_storage_info |
    | `aws_qbusiness_application` | The index of the application is billed by the hour, and the code does not show its kind or size; add it as an outside service |
    | `aws_sagemaker_app` | The instance is the default of the user profile or domain; set resource_spec.instance_type |
    | `aws_sagemaker_hyper_parameter_tuning_job` | The price of spot machines, or of a tuning job with several definitions or machine types, is only known after it has run; add its cost as an outside service |
    | `aws_sagemaker_labeling_job` | The fee for each task of a public workforce is billed on top, times the workers who see each object; add it as an outside service |
    | `aws_sagemaker_training_job` | The saving of managed spot training changes from day to day and is only known after the job; without it the job costs at most what the same machines cost on demand |
    | `aws_sagemaker_training_job` | A job without one type of machine, on instance groups or serverless, is billed by the group or by the tokens it learns from; add its cost as an outside service |
    | `aws_timestreaminfluxdb_db_cluster` | A cluster of InfluxDB 3 has as many nodes as its parameter group says, which the code does not show; add its nodes and what it stores as an outside service |

??? note "Charges left out until you give a figure: 106"

    | Type | Charge | Figure to give |
    | --- | --- | --- |
    | `aws_acmpca_certificate_authority` | `certificates` | `certificates_per_month` |
    | `aws_amplify_app` | `ssr_requests` | `requests_per_month` |
    | `aws_amplify_app` | `ssr_duration` | `compute_gb_seconds_per_month` |
    | `aws_appsync_api` | `connection_minutes` | `connection_minutes_per_month` |
    | `aws_appsync_graphql_api` | `realtime_updates` | `realtime_messages_per_month` |
    | `aws_appsync_graphql_api` | `connection_minutes` | `connection_minutes_per_month` |
    | `aws_cloudfront_distribution` | `data_to_origin` | `bytes_to_origin_per_month` |
    | `aws_cloudfront_distribution` | `data_out_united_states` | `bytes_out_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_distribution` | `https_requests_united_states` | `requests_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_distribution` | `data_to_origin_united_states` | `bytes_to_origin_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_distribution` | `data_out_canada` | `bytes_out_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_distribution` | `https_requests_canada` | `requests_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_distribution` | `data_to_origin_canada` | `bytes_to_origin_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_distribution` | `data_out_europe` | `bytes_out_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_distribution` | `https_requests_europe` | `requests_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_distribution` | `data_to_origin_europe` | `bytes_to_origin_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_distribution` | `data_out_india` | `bytes_out_per_month`, `viewer_share_india` |
    | `aws_cloudfront_distribution` | `https_requests_india` | `requests_per_month`, `viewer_share_india` |
    | `aws_cloudfront_distribution` | `data_to_origin_india` | `bytes_to_origin_per_month`, `viewer_share_india` |
    | `aws_cloudfront_distribution` | `data_out_japan` | `bytes_out_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_distribution` | `https_requests_japan` | `requests_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_distribution` | `data_to_origin_japan` | `bytes_to_origin_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_distribution` | `data_out_australia` | `bytes_out_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_distribution` | `https_requests_australia` | `requests_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_distribution` | `data_to_origin_australia` | `bytes_to_origin_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_distribution` | `data_out_asia_pacific` | `bytes_out_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_distribution` | `https_requests_asia_pacific` | `requests_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_distribution` | `data_to_origin_asia_pacific` | `bytes_to_origin_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_distribution` | `data_out_middle_east` | `bytes_out_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_distribution` | `https_requests_middle_east` | `requests_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_distribution` | `data_to_origin_middle_east` | `bytes_to_origin_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_distribution` | `data_out_south_africa` | `bytes_out_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_distribution` | `https_requests_south_africa` | `requests_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_distribution` | `data_to_origin_south_africa` | `bytes_to_origin_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_distribution` | `data_out_south_america` | `bytes_out_per_month`, `viewer_share_south_america` |
    | `aws_cloudfront_distribution` | `https_requests_south_america` | `requests_per_month`, `viewer_share_south_america` |
    | `aws_cloudfront_distribution` | `data_to_origin_south_america` | `bytes_to_origin_per_month`, `viewer_share_south_america` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin` | `bytes_to_origin_per_month` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_united_states` | `bytes_out_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_united_states` | `requests_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_united_states` | `bytes_to_origin_per_month`, `viewer_share_united_states` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_canada` | `bytes_out_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_canada` | `requests_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_canada` | `bytes_to_origin_per_month`, `viewer_share_canada` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_europe` | `bytes_out_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_europe` | `requests_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_europe` | `bytes_to_origin_per_month`, `viewer_share_europe` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_india` | `bytes_out_per_month`, `viewer_share_india` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_india` | `requests_per_month`, `viewer_share_india` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_india` | `bytes_to_origin_per_month`, `viewer_share_india` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_japan` | `bytes_out_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_japan` | `requests_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_japan` | `bytes_to_origin_per_month`, `viewer_share_japan` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_australia` | `bytes_out_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_australia` | `requests_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_australia` | `bytes_to_origin_per_month`, `viewer_share_australia` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_asia_pacific` | `bytes_out_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_asia_pacific` | `requests_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_asia_pacific` | `bytes_to_origin_per_month`, `viewer_share_asia_pacific` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_middle_east` | `bytes_out_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_middle_east` | `requests_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_middle_east` | `bytes_to_origin_per_month`, `viewer_share_middle_east` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_south_africa` | `bytes_out_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_south_africa` | `requests_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_south_africa` | `bytes_to_origin_per_month`, `viewer_share_south_africa` |
    | `aws_cloudfront_multitenant_distribution` | `data_out_south_america` | `bytes_out_per_month`, `viewer_share_south_america` |
    | `aws_cloudfront_multitenant_distribution` | `https_requests_south_america` | `requests_per_month`, `viewer_share_south_america` |
    | `aws_cloudfront_multitenant_distribution` | `data_to_origin_south_america` | `bytes_to_origin_per_month`, `viewer_share_south_america` |
    | `aws_cloudtrail_event_data_store` | `queries` | `scanned_bytes_per_month` |
    | `aws_cloudwatch_contributor_insight_rule` | `matched_events` | `messages_per_month` |
    | `aws_cognito_user_pool` | `federated_users` | `federated_active_users` |
    | `aws_cognito_user_pool` | `machine_tokens` | `machine_token_requests_per_month` |
    | `aws_dynamodb_table` | `stream_reads` | `stream_read_requests_per_month` |
    | `aws_efs_file_system` | `infrequent_access_storage` | `infrequent_access_stored_bytes` |
    | `aws_efs_file_system` | `archive_storage` | `archive_stored_bytes` |
    | `aws_efs_file_system` | `infrequent_access_reads` | `infrequent_access_read_bytes_per_month` |
    | `aws_fsx_ontap_file_system` | `capacity_pool` | `archive_stored_bytes` |
    | `aws_inspector2_enabler` | `container_rescans` | `image_rescans_per_month` |
    | `aws_iot_topic_rule` | `connection_minutes` | `connection_minutes_per_month` |
    | `aws_kinesis_video_stream` | `data_out` | `sent_bytes_per_month` |
    | `aws_launch_configuration` | `instance_hours` | `instance_count` |
    | `aws_launch_template` | `instance_hours` | `instance_count` |
    | `aws_macie2_account` | `data_inspected` | `scanned_bytes_per_month` |
    | `aws_nat_gateway` | `other_data_processed` | `other_bytes_processed_per_month` |
    | `aws_prometheus_workspace` | `query_samples` | `query_samples_per_month` |
    | `aws_s3_bucket` | `infrequent_access_storage` | `infrequent_access_stored_bytes` |
    | `aws_s3_bucket` | `one_zone_storage` | `one_zone_stored_bytes` |
    | `aws_s3_bucket` | `glacier_instant_storage` | `glacier_instant_stored_bytes` |
    | `aws_s3_bucket` | `glacier_flexible_storage` | `glacier_stored_bytes` |
    | `aws_s3_bucket` | `deep_archive_storage` | `archive_stored_bytes` |
    | `aws_s3_bucket` | `intelligent_tiering_storage` | `intelligent_tiering_stored_bytes` |
    | `aws_s3_bucket` | `intelligent_tiering_monitoring` | `monitored_objects` |
    | `aws_s3_bucket` | `infrequent_access_retrieval` | `infrequent_access_read_bytes_per_month` |
    | `aws_s3_bucket` | `glacier_instant_retrieval` | `glacier_instant_read_bytes_per_month` |
    | `aws_s3_bucket` | `infrequent_access_early_deletion` | `infrequent_access_early_deleted_byte_months` |
    | `aws_s3_bucket` | `glacier_instant_early_deletion` | `glacier_instant_early_deleted_byte_months` |
    | `aws_s3_bucket` | `lifecycle_transitions` | `lifecycle_transitions_per_month` |
    | `aws_s3_bucket_metadata_configuration` | `objects` | `monitored_objects` |
    | `aws_s3_directory_bucket` | `data_uploaded` | `received_bytes_per_month` |
    | `aws_s3_directory_bucket` | `data_retrieved` | `sent_bytes_per_month` |
    | `aws_s3tables_table_bucket` | `monitored_objects` | `monitored_objects` |
    | `aws_sagemaker_mlflow_tracking_server` | `storage` | `stored_bytes` |
    | `aws_securityhub_account` | `findings` | `findings_per_month` |
    | `aws_ses_domain_identity` | `attachments` | `sent_bytes_per_month` |
    | `aws_sesv2_email_identity` | `attachments` | `sent_bytes_per_month` |
    | `aws_xray_group` | `traces` | `traces_per_month` |

The figures of 412 charges are [worked out](../getting-started/estimate.md#figures-nobody-gave).

### Azure

Compared with the documentation of `hashicorp/azurerm` of 2026-12-18, after version 5.16.0.

??? note "Types that are not known: 1"

    `azurerm_virtual_network_gateway_nat_rule`

??? note "Types without a price, and what to add: 86"

    | Type | Why, and what to do |
    | --- | --- |
    | `azurerm_analysis_services_server` | The server has an hourly price by its SKU, once more for each replica; add it with the price from the Analysis Services page as an outside service |
    | `azurerm_app_service_environment_v3` | The App Service plans in the environment (I1v2 and up) carry its price; an empty one is billed as one I1v2 Windows instance |
    | `azurerm_application_insights_web_test` | A multi-step web test has a fixed monthly price that is on the Azure Monitor page; add it as an outside service, or use an azurerm_application_insights_standard_web_test, which is priced by the run |
    | `azurerm_arc_kubernetes_cluster_extension` | Some extensions, such as Defender, bill the vCPUs of a cluster outside Azure; add the price of this one as an outside service |
    | `azurerm_arc_kubernetes_flux_configuration` | GitOps on an Arc cluster bills each vCPU above six by the month; add the vCPUs with the rate of the Azure Arc page as an outside service |
    | `azurerm_arc_kubernetes_provisioned_cluster` | The cluster runs on machines of your own that pay for Azure Local; add their cores there or as an outside service |
    | `azurerm_batch_pool` | The pool pays for its nodes as virtual machines; describe the usual number as azurerm_linux_virtual_machine_scale_set |
    | `azurerm_bot_channels_registration`, `azurerm_bot_service_azure_bot`, `azurerm_bot_web_app` | An S1 bot pays for each message on premium channels such as Direct Line; add your monthly messages with the rate of the Bot Service page as an outside service |
    | `azurerm_cdn_frontdoor_edge_action` | Edge actions are in preview and Microsoft lists no price for them yet; add it when it is on the Front Door page as an outside service |
    | `azurerm_cognitive_account` | Each kind of AI service has its own unit; add the calls or tokens you expect as an outside service with the price from its page |
    | `azurerm_cognitive_deployment` | The price depends on the model and its tokens; add it as an outside service with your price per request |
    | `azurerm_communication_service` | The service bills what it sends and has no price of its own; add your messages, minutes and e-mails with the rates of the Communication Services pages as an outside service |
    | `azurerm_confidential_ledger` | A ledger has a daily price; add it as an outside service with the price from its page |
    | `azurerm_container_app_environment` | A dedicated workload profile pays a management fee and for its vCPUs and memory; add it as an outside service |
    | `azurerm_cosmosdb_cassandra_datacenter` | Each node has an hourly price by its SKU and its P30 disks a monthly one; add node_count nodes with the rates of the Managed Instance for Apache Cassandra page as an outside service |
    | `azurerm_dashboard_grafana` | A Standard workspace has an hourly price for its instance, twice with zone redundancy or size X2, and a monthly one for each active user; add both from the Azure Managed Grafana page as an outside service |
    | `azurerm_data_protection_backup_instance_mysql_flexible_server` | The backup of MySQL flexible servers is in preview and Microsoft lists no price yet for its fee, one for each 250 GB of the database; add it as an outside service when it is on the Azure Backup page |
    | `azurerm_data_share` | A share bills each data set in a snapshot and the vCore hours to copy it; add your snapshots with the rates of the Data Share page as an outside service |
    | `azurerm_database_migration_service` | A Premium service is free for six months; if you keep it longer, add its hourly price from the Database Migration Service page as an outside service |
    | `azurerm_databox_edge_device` | The device has a monthly price by model and a one-time shipping fee; add them from the Azure Stack Edge page as an outside service |
    | `azurerm_datadog_monitor` | Datadog sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_dev_center_project_pool` | A pool costs nothing until people make dev boxes in it; add their number with the monthly most of their size from the Dev Box page as an outside service |
    | `azurerm_digital_twins_instance` | The instance bills operations, messages and query units; add your monthly numbers with the rates of the Digital Twins page as an outside service |
    | `azurerm_dynatrace_monitor` | Dynatrace sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_elastic_cloud_elasticsearch` | Elastic sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_eventgrid_partner_namespace` | Events that come in through the namespace count as Event Grid operations; add your monthly millions with the rate of the Event Grid page as an outside service |
    | `azurerm_fabric_capacity` | The capacity has an hourly price for each capacity unit, 64 of them in an F64; add it with the price from the Microsoft Fabric page as an outside service |
    | `azurerm_fluid_relay_server` | The service bills operations, connection minutes and storage; add your figures with the rates of the Fluid Relay page as an outside service |
    | `azurerm_graph_services_account` | Metered interfaces of Microsoft Graph bill each call or object; add yours with the rates of the page of metered interfaces as an outside service |
    | `azurerm_healthbot` | A plan above F0 has a monthly price with a number of messages, more of them extra; add it from the healthcare agent service page as an outside service |
    | `azurerm_healthcare_dicom_service` | The DICOM service bills its storage and each request; add your figures with the rates of the Azure Health Data Services page as an outside service |
    | `azurerm_healthcare_fhir_service`, `azurerm_healthcare_service` | The FHIR service bills its storage and each request, with an allowance; add your figures with the rates of the Azure Health Data Services page as an outside service |
    | `azurerm_healthcare_medtech_service` | The MedTech service bills the messages it reads and normalizes; add your monthly number with the rate of the Azure Health Data Services page as an outside service |
    | `azurerm_iot_security_solution` | Defender for IoT bills the devices or messages of the hub; add them with the rates of its page as an outside service |
    | `azurerm_iotcentral_application` | An application bills each device by the month, the first two free; add your devices with the rate of its plan from the IoT Central page as an outside service |
    | `azurerm_kubernetes_cluster_extension` | The publisher bills this extension through the Azure marketplace; add the price of its plan as an outside service |
    | `azurerm_load_test` | Load testing bills the hours of virtual users beyond those included in a monthly fee; add both from the Azure Load Testing page as an outside service |
    | `azurerm_log_analytics_solution`, `azurerm_sentinel_log_analytics_workspace_onboarding` | The workspace is not in this stack, so its logs are not known; add the GB it takes in each month with the price from the Microsoft Sentinel page as an outside service |
    | `azurerm_logic_app_workflow` | A workflow pays for each action and connector call; add the number you expect as an outside service with the price from the Logic Apps page |
    | `azurerm_machine_learning_compute_cluster` | Nodes are billed as virtual machines of the same size while jobs run; give the hours as an outside service |
    | `azurerm_machine_learning_compute_instance` | The machine is billed as a virtual machine of the same size while it runs; describe it as azurerm_linux_virtual_machine or give the hours as an outside service |
    | `azurerm_machine_learning_registry` | The registry makes a Premium container registry and a storage account in every region it is in; add an azurerm_container_registry and an azurerm_storage_account for each |
    | `azurerm_maps_account` | Maps bill requests by kind above a free amount; add your monthly transactions with the rates of the Azure Maps page as an outside service |
    | `azurerm_mssql_virtual_machine` | A pay-as-you-go SQL Server licence is billed by vCPU on top of the machine; add it as an outside service, or set the licence to AHUB if you bring your own |
    | `azurerm_new_relic_monitor` | New Relic sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_nginx_deployment` | F5 sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_oracle_autonomous_database`, `azurerm_oracle_autonomous_database_backup`, `azurerm_oracle_autonomous_database_clone_from_backup`, `azurerm_oracle_autonomous_database_clone_from_database`, `azurerm_oracle_autonomous_database_cross_region_disaster_recovery`, `azurerm_oracle_cloud_vm_cluster`, `azurerm_oracle_exadata_infrastructure`, `azurerm_oracle_exascale_database_storage_vault` | Oracle sets the price of its databases on Azure and bills it through the marketplace; add your monthly price as an outside service |
    | `azurerm_palo_alto_next_generation_firewall_virtual_hub_local_rulestack`, `azurerm_palo_alto_next_generation_firewall_virtual_hub_panorama`, `azurerm_palo_alto_next_generation_firewall_virtual_hub_strata_cloud_manager`, `azurerm_palo_alto_next_generation_firewall_virtual_network_local_rulestack`, `azurerm_palo_alto_next_generation_firewall_virtual_network_panorama`, `azurerm_palo_alto_next_generation_firewall_virtual_network_strata_cloud_manager`, `azurerm_palo_alto_virtual_network_appliance` | Palo Alto Networks sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_playwright_workspace` | A workspace bills the minutes of its browsers by operating system; add your monthly minutes with the rates of its page as an outside service |
    | `azurerm_purview_account` | Purview pays for capacity units and scans; add them as an outside service |
    | `azurerm_qumulo_file_system` | Qumulo sets the price and bills it through the Azure marketplace; add the price of your plan as an outside service |
    | `azurerm_relay_namespace` | Each listener pays by the hour; add it as an outside service |
    | `azurerm_route_server` | A route server has an hourly price; add it as an outside service with the price from its page |
    | `azurerm_site_recovery_replicated_vm` | A replicated machine has a monthly price after its first 31 days, and its replica disks cost as managed disks; add both |
    | `azurerm_site_recovery_vmware_replicated_vm` | A machine replicated to Azure has a monthly fee, and its replica disks cost as managed disks; add both from the Site Recovery page as an outside service |
    | `azurerm_spring_cloud_service` | The service is retired in 2028 and bills a base price with vCPUs and memory above it; add your plan from the Azure Spring Apps page as an outside service |
    | `azurerm_stack_hci_cluster` | Azure Local bills every physical core of its machines by the month after 60 days; add your cores with the rate of its page as an outside service |
    | `azurerm_storage_discovery_workspace` | The Standard plan bills the storage accounts and the objects it analyses; add yours with the rates of its page as an outside service |
    | `azurerm_stream_analytics_cluster` | A cluster has an hourly price for each streaming unit it holds, used or not; add streaming_capacity times the price of a dedicated unit from the Stream Analytics page as an outside service |
    | `azurerm_stream_analytics_job` | A job pays for its streaming units by the hour while it runs; add streaming_units times running hours as an outside service |
    | `azurerm_trusted_signing_account` | The account has a monthly price by tier that includes a number of signatures; add it from the Artifact Signing page as an outside service |
    | `azurerm_video_indexer_account` | The account bills each minute it indexes by preset; add your minutes with the rates of the Video Indexer page as an outside service |
    | `azurerm_virtual_hub_security_partner_provider` | A hub with a partner's security has an hourly price on the Firewall Manager page and the partner bills its own service; add both as an outside service |
    | `azurerm_virtual_machine_implicit_data_disk_from_source` | The code does not name the type of the disk; add an azurerm_managed_disk of its size and type instead |
    | `azurerm_vmware_cluster` | Each host has an hourly price by its SKU; add cluster_node_count hosts with your price as an outside service |
    | `azurerm_vmware_private_cloud` | The host price is not in a public price list for every region; add it as an outside service with your price |
    | `azurerm_web_pubsub` | A unit has a daily price; add it as an outside service with the price from its page |
    | `azurerm_workloads_sap_single_node_virtual_instance`, `azurerm_workloads_sap_three_tier_virtual_instance` | The virtual instance makes machines and disks that are not resources of this stack; add them as azurerm_linux_virtual_machine and azurerm_managed_disk with the sizes written here |

??? note "Settings without a price, in 20 other types"

    | Type | Why, and what to do |
    | --- | --- |
    | `azurerm_container_group` | Only the first container of the group is counted; add the CPU and memory of the others as an outside service |
    | `azurerm_cosmosdb_postgresql_cluster` | The pricing page has rates for general purpose coordinators and memory optimized workers only; add the compute of this edition as an outside service |
    | `azurerm_data_factory_integration_runtime_azure_ssis` | The runtime creates a database for the SSIS catalog on the SQL server in catalog_info, billed by its pricing tier; add an azurerm_mssql_database of that tier or an outside service for it |
    | `azurerm_dedicated_hardware_security_module` | A payment HSM has an hourly price by its throughput that is on the Azure Payment HSM page; add it as an outside service |
    | `azurerm_express_route_circuit`, `azurerm_express_route_port` | The billing zone of this peering location is not known; add the monthly price from the ExpressRoute page as an outside service |
    | `azurerm_express_route_circuit_connection` | A circuit is not in this stack, so its bandwidth and billing zone are not known; add the Global Reach add-on from the ExpressRoute page as an outside service |
    | `azurerm_express_route_port` | Microsoft lists no price for ports with unlimited data at a metro location; ask for one and add it as an outside service |
    | `azurerm_kubernetes_automatic_cluster` | The cluster picks its own nodes; say what they usually are with --cluster node_type=, or describe them as azurerm_linux_virtual_machine |
    | `azurerm_linux_virtual_machine_scale_set`, `azurerm_windows_virtual_machine_scale_set` | Only the first eight data disks of an instance are priced |
    | `azurerm_linux_virtual_machine_scale_set`, `azurerm_windows_virtual_machine_scale_set` | Data disks of the kinds Premium SSD v2 and Ultra Disk are not priced on a scale set |
    | `azurerm_monitor_action_group` | Text messages and calls are billed by country; add the number you expect as an outside service with the price from the Azure Monitor page |
    | `azurerm_mssql_database` | The database is in an elastic pool, which carries the price (azurerm_mssql_elasticpool) |
    | `azurerm_mssql_database` | Only Gen5, serverless and DTU sizes are priced so far; add this one as an outside service with the price from the SQL Database page |
    | `azurerm_mysql_flexible_server` | This MySQL version is past the end of Azure's standard support and pays for every vCore hour on top (https://learn.microsoft.com/azure/mysql/concepts-version-policy); the price snapshot has no meter for it yet, so add it under services in the load definitions with the price from the Azure Database for MySQL page |
    | `azurerm_orchestrated_virtual_machine_scale_set` | The scale set names no size of its own; its machines are priced on azurerm_linux_virtual_machine or azurerm_windows_virtual_machine |
    | `azurerm_postgresql_flexible_server` | The second burstable series is not priced so far; add it as an outside service with the price from the PostgreSQL page |
    | `azurerm_redhat_openshift_cluster` | OpenShift has a fee for each vCPU of the worker nodes that is on the Azure Red Hat OpenShift page; add node_count times the vCPUs of a worker as an outside service. The machines and disks are priced |
    | `azurerm_security_center_subscription_pricing` | The Containers plan replaces this one; use the resource type Containers, which is priced |
    | `azurerm_security_center_subscription_pricing` | This is a classic plan that bills by the request, and its rate is no longer on the Defender page; move to the current plan, which is priced, or add your rate as an outside service |
    | `azurerm_security_center_subscription_pricing` | Defender for APIs has a fixed monthly price for each of its five plans and one for calls above it; add the price of your plan from the Defender page as an outside service |
    | `azurerm_security_center_subscription_pricing` | Defender for AI services bills the tokens it scans; add your monthly tokens with the price for 1,000 tokens from the Defender page as an outside service |
    | `azurerm_service_fabric_managed_cluster` | Only the first four node types are priced; add the others as machines of their own |
    | `azurerm_storage_account` | A FileStorage account is priced by the shares in it (azurerm_storage_share) |
    | `azurerm_storage_account` | Premium page blobs are billed by the size of each blob; give each disk as azurerm_managed_disk |
    | `azurerm_virtual_machine` | Unmanaged disks are page blobs of a storage account; give their size as stored data there |

??? note "Charges left out until you give a figure: 16"

    | Type | Charge | Figure to give |
    | --- | --- | --- |
    | `azurerm_cdn_frontdoor_profile` | `data_to_origin` | `bytes_to_origin_per_month` |
    | `azurerm_container_registry` | `extra_storage` | `stored_bytes` |
    | `azurerm_cosmosdb_account` | `provisioned_throughput` | `provisioned_ru_per_s` |
    | `azurerm_data_factory` | `data_movement` | `diu_hours_per_month` |
    | `azurerm_data_factory` | `pipeline_activities` | `running_hours_per_month` |
    | `azurerm_frontdoor` | `data_in` | `bytes_to_origin_per_month` |
    | `azurerm_monitor_workspace` | `query_samples` | `query_samples_per_month` |
    | `azurerm_network_ddos_protection_plan` | `extra_addresses` | `connections_beyond_included` |
    | `azurerm_point_to_site_vpn_gateway` | `user_hours` | `connection_minutes_per_month` |
    | `azurerm_security_center_storage_defender` | `storage_transactions` | `transactions_over_limit_per_month` |
    | `azurerm_security_center_subscription_pricing` | `storage_transactions` | `transactions_over_limit_per_month` |
    | `azurerm_security_center_subscription_pricing` | `image_scans` | `image_scans_over_limit_per_month` |
    | `azurerm_signalr_service` | `messages` | `messages_per_month` |
    | `azurerm_storage_account` | `early_deletion` | `early_deleted_bytes` |
    | `azurerm_storage_queue` | `capacity` | `stored_bytes` |
    | `azurerm_virtual_network_gateway` | `extra_point_to_site` | `connections_beyond_included` |

??? note "Price filters never compared with a real price row: 26"

    - `azurerm_active_directory_domain_service`: `domain_hours`
    - `azurerm_active_directory_domain_service_replica_set`: `domain_hours`
    - `azurerm_application_insights`: `sentinel_ingestion`
    - `azurerm_log_analytics_workspace`: `sentinel_ingestion`, `sentinel_commitment_tier`
    - `azurerm_mssql_managed_instance_security_alert_policy`: `defender`
    - `azurerm_mssql_server_security_alert_policy`: `defender`
    - `azurerm_security_center_storage_defender`: `storage_account`, `storage_transactions`, `malware_scanning`
    - `azurerm_security_center_subscription_pricing`: `servers`, `sql_servers`, `sql_machines`, `mysql_servers`, `postgresql_servers`, `cosmos_request_units`, `storage_accounts`, `storage_transactions`, `malware_scanning`, `container_vcpus`, `image_scans`, `app_service_instances`, `key_vaults`, `subscription`, `posture`, `dns_queries`

The figures of 123 charges are [worked out](../getting-started/estimate.md#figures-nobody-gave).

### Google Cloud

Compared with the documentation of `hashicorp/google` of 2026-12-16, after version 8.12.0.

??? note "Types that are not known: 81"

    `google_agent_identity_auth_provider`, `google_agent_registry_binding`, `google_agent_registry_service`, `google_agent_registry_skill`, `google_agent_registry_skill_revision`, `google_agentic_applications_analyst_agent_persona`, `google_apigee_nat_address`, `google_apihub_addon`, `google_apihub_api_hub_instance`, `google_backup_dr_restore_workload`, `google_beyondcorp_security_gateway`, `google_beyondcorp_security_gateway_application`, `google_chronicle_data_export`, `google_cloud_security_compliance_cloud_control`, `google_cloud_security_compliance_framework`, `google_cloud_security_compliance_framework_deployment`, `google_cloud_support_support_event_subscription`, `google_compute_network_edge_security_service`, `google_compute_public_advertised_prefix`, `google_compute_public_delegated_prefix`, `google_data_lineage_open_lineage_job`, `google_dataproc_metastore_federation`, `google_design_center_application`, `google_design_center_application_template`, `google_design_center_catalog`, `google_design_center_catalog_template`, `google_design_center_catalog_template_revision`, `google_design_center_component`, `google_design_center_connection`, `google_design_center_policy`, `google_design_center_share`, `google_design_center_space`, `google_dialogflow_companion_agent`, `google_dialogflow_generator`, `google_dialogflow_sip_trunk`, `google_discovery_engine_chat_engine`, `google_document_ai_warehouse_document_schema`, `google_document_ai_warehouse_location`, `google_firestore_change_stream`, `google_gemini_data_analytics_data_agent`, `google_hypercomputecluster_cluster`, `google_license_manager_configuration`, `google_network_connectivity_multicloud_data_transfer_config`, `google_network_connectivity_transport`, `google_network_management_network_monitoring_provider`, `google_network_security_sac_attachment`, `google_network_security_sac_realm`, `google_network_security_ull_mirroring_collector`, `google_network_security_ull_mirroring_collector_rule`, `google_network_security_ull_mirroring_engine`, `google_network_services_agent_connectivity_template`, `google_network_services_agent_gateway`, `google_network_services_cdn_edge_extension`, `google_network_services_multicast_consumer_association`, `google_network_services_multicast_domain`, `google_network_services_multicast_domain_activation`, `google_network_services_multicast_domain_group`, `google_network_services_multicast_group_consumer_activation`, `google_network_services_multicast_group_producer_activation`, `google_network_services_multicast_group_range`, `google_network_services_multicast_group_range_activation`, `google_network_services_multicast_producer_association`, `google_network_services_telemetry_policy`, `google_oracle_database_cloud_exadata_infrastructure_exascale_config`, `google_oracle_database_cloud_vm_cluster_identity_connector`, `google_oracle_database_database_connection`, `google_oracle_database_exadb_vm_cluster_identity_connector`, `google_oracle_database_goldengate_connection`, `google_oracle_database_goldengate_connection_assignment`, `google_pubsub_lite_reservation`, `google_pubsub_lite_subscription`, `google_pubsub_lite_topic`, `google_secret_manager_regional_secret_managed_rotation`, `google_vertex_ai_model_development_cluster`, `google_vertex_ai_model_garden_enable_model`, `google_vertex_ai_online_evaluator`, `google_vertex_ai_rag_corpus`, `google_vertex_ai_rag_engine_config`, `google_vertex_ai_rag_file`, `google_vertex_ai_semantic_governance_policy_engine`, `google_vmwareengine_external_address`

??? note "Types without a price, and what to add: 37"

    | Type | Why, and what to do |
    | --- | --- |
    | `google_api_gateway_gateway` | API Gateway bills its calls through Service Control, whose price is not in the price list under a name of its own; two million calls a month are free, and further ones can go under services in the load definitions |
    | `google_apigee_organization` | Apigee is billed by environment and calls, or on a contract; add your monthly fee under services in the load definitions |
    | `google_assured_workloads_v2_workload`, `google_assured_workloads_workload` | A Premium control package adds a percentage to every charge in its folder; which resources are in the folder is not in the code |
    | `google_backup_dr_backup_vault` | The vault bills the data it protects at a price for each kind of workload; add it under services in the load definitions |
    | `google_backup_dr_management_server` | The price depends on the kind and size of what the server protects, which is not in the code; add it under services in the load definitions |
    | `google_bigquery_capacity_commitment`, `google_compute_region_commitment` | A commitment lowers the price of what the stack already pays for by the hour; set its share and length under commitments in the project settings |
    | `google_bigtable_memory_layer` | The first 40,000 in-memory reads a second of a node come with its price; more are charged as a multiple of the node price, so add that part under services in the load definitions |
    | `google_chronicle_feed` | Google Security Operations is sold in packages by the data that is brought in; add what you pay under services in the load definitions |
    | `google_compute_future_reservation` | The machines are billed as a reservation from the start time on; model them as google_compute_reservation, or add them under services in the load definitions |
    | `google_compute_node_group` | Sole-tenant nodes are billed as whole machines plus a premium; add the node price under services in the load definitions |
    | `google_compute_wire_group` | Google gives the price of a wire on request; add what you pay under services in the load definitions |
    | `google_container_attached_cluster` | The price of attached clusters is on the pricing page of GKE but not in the price list that Stackweight reads; add it under services in the load definitions |
    | `google_data_pipeline_pipeline` | The pipeline has no price of its own, but every Dataflow job it starts is billed for its workers; describe the job as google_dataflow_flex_template_job |
    | `google_dataflow_job` | A job is billed for its workers while it runs; add its usual monthly cost under services in the load definitions |
    | `google_dataplex_task` | The task is billed as Spark batches by the time it runs; add it under services in the load definitions |
    | `google_dataproc_gdc_service_instance`, `google_dataproc_gdc_spark_application` | Google publishes no price for Spark on Google Distributed Cloud; add what your contract says under services in the load definitions |
    | `google_dns_outbound_endpoint` | The charge starts on 25 January 2027 and its price is not in the list that Stackweight reads; from then on add it under services in the load definitions |
    | `google_edgecontainer_cluster`, `google_edgecontainer_node_pool` | Distributed Cloud is billed for its hardware on a term of 36 or 60 months; add what you pay under services in the load definitions |
    | `google_firebase_app_hosting_build` | App Hosting builds the app with Cloud Build and charges its build minutes; add them to a google_cloudbuild_trigger, or under services in the load definitions |
    | `google_firebase_extensions_instance` | The extension has no price of its own, but the functions, buckets and other services it sets up in your project are billed; describe them as their own resources |
    | `google_looker_instance` | Looker is sold on a contract; add your monthly fee under services in the load definitions |
    | `google_network_services_edge_cache_origin` | Media CDN is sold on an agreement; add your monthly cost for the origin under services in the load definitions |
    | `google_network_services_edge_cache_service` | Media CDN is sold on an agreement; add your monthly cost for the service under services in the load definitions |
    | `google_oracle_database_autonomous_database`, `google_oracle_database_cloud_exadata_infrastructure`, `google_oracle_database_cloud_vm_cluster`, `google_oracle_database_db_system`, `google_oracle_database_exadb_vm_cluster`, `google_oracle_database_exascale_db_storage_vault`, `google_oracle_database_goldengate_deployment` | Oracle sells its databases on Google Cloud through the marketplace at its own prices; add what you pay under services in the load definitions |
    | `google_vertex_ai_endpoint` | An endpoint is billed for the machines of the models deployed to it; describe them as google_compute_instance |
    | `google_vertex_ai_pipeline_job` | The fee of a pipeline run is not in the price list that Stackweight reads, and the machines of its steps are in the pipeline file; add both under services in the load definitions |
    | `google_vertex_ai_training_pipeline` | The machines and the hours of the training are in its own input document; add them under services in the load definitions |

??? note "Settings without a price, in 22 other types"

    | Type | Why, and what to do |
    | --- | --- |
    | `google_apigee_environment` | The code does not name the type of the environment, as with an organization on a subscription; set type (BASE, INTERMEDIATE or COMPREHENSIVE) to price it, or add the monthly fee under services in the load definitions |
    | `google_composer_environment` | The workers, scheduler, web server and database of the environment are billed by vCPU, memory and storage as they scale; add their usual monthly cost under services in the load definitions |
    | `google_compute_disk_async_replication` | The size and the type of the first disk are not in the code |
    | `google_compute_instance`, `google_compute_instance_group_manager`, `google_compute_region_instance_group_manager` | The image carries a paid licence (SUSE, SQL Server or RHEL for SAP) that is billed by vCPU; add it under services in the load definitions with the price from the premium images page |
    | `google_compute_instance_group_manager`, `google_compute_region_instance_group_manager` | The template has more than three disks; the ones after the third are not added up |
    | `google_compute_interconnect_attachment` | The partner sets the capacity of the attachment, and its price follows from that; set bandwidth to price it |
    | `google_discovery_engine_license_config` | The price list has no monthly price for this edition and term; add it under services in the load definitions |
    | `google_document_ai_processor` | The price of this kind of processor is on the Document AI pricing page; add it under services in the load definitions |
    | `google_gkeonprem_vmware_node_pool` | Set cpus and replicas in config to price the pool |
    | `google_kms_crypto_key_version` | The price of an asymmetric version in hardware depends on its algorithm, which is billed on google_kms_crypto_key; set active_key_versions there |
    | `google_spanner_instance` | A multi-region configuration bills each replica at the price of its place and the data sent between them; add its price per node from the Spanner page under services in the load definitions |
    | `google_spanner_instance_partition` | The partition is kept in another place than the region of its provider; set that region on the provider block of the partition to price it |
    | `google_sql_database_instance` | The data cache is billed for the local SSD that comes with the machine size; add it under services in the load definitions with the price from the Cloud SQL page |
    | `google_tpu_v2_queued_resource`, `google_tpu_v2_vm` | The number of chips comes from accelerator_type; name one of v2 to v6e, or add the price of the chips under services in the load definitions |
    | `google_vertex_ai_custom_job` | A job on Spot machines pays their Spot price and a management fee; describe its machines as google_compute_instance with a Spot provisioning model |
    | `google_vertex_ai_custom_job` | The worker pools have different machine types; split the job into one for each type to price it |
    | `google_vertex_ai_endpoint_with_model_garden_deployment` | The code leaves the machine to the model; set dedicated_resources in deploy_config to price it |
    | `google_vertex_ai_persistent_resource` | The pools have different machine types; split the resource into one for each type to price it |
    | `google_vmwareengine_cluster`, `google_vmwareengine_private_cloud` | The price of this node type is on the VMware Engine pricing page; add it under services in the load definitions |
    | `google_workbench_instance` | The GPUs of the notebook are billed by the hour; describe the same machine as google_compute_instance with guest_accelerator to price them |

??? note "Charges left out until you give a figure: 30"

    | Type | Charge | Figure to give |
    | --- | --- | --- |
    | `google_container_cluster` | `pod_storage` | `pod_storage_gib` |
    | `google_dialogflow_cx_agent` | `voice` | `audio_seconds_per_month` |
    | `google_healthcare_dicom_store` | `converted_data` | `transcoded_bytes_per_month` |
    | `google_healthcare_fhir_store` | `complex_requests` | `complex_requests_per_month` |
    | `google_healthcare_fhir_store` | `multi_operation_requests` | `multi_operation_requests_per_month` |
    | `google_scc_event_threat_detection_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_event_threat_detection_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_event_threat_detection_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_folder_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_folder_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_folder_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_management_folder_security_health_analytics_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_management_folder_security_health_analytics_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_management_folder_security_health_analytics_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_management_organization_event_threat_detection_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_management_organization_event_threat_detection_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_management_organization_event_threat_detection_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_management_organization_security_health_analytics_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_management_organization_security_health_analytics_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_management_organization_security_health_analytics_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_management_project_security_health_analytics_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_management_project_security_health_analytics_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_management_project_security_health_analytics_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_organization_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_organization_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_organization_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_scc_project_custom_module` | `storage_writes` | `class_a_operations_per_month` |
    | `google_scc_project_custom_module` | `storage_reads` | `class_b_operations_per_month` |
    | `google_scc_project_custom_module` | `bigquery_analysis` | `scanned_bytes_per_month` |
    | `google_workflows_workflow` | `external_steps` | `external_steps_per_month` |

??? note "Price filters never compared with a real price row: 37"

    - `google_cloud_run_service`: `idle_vcpu_seconds`, `idle_memory_seconds`
    - `google_cloud_run_v2_service`: `idle_vcpu_seconds`, `idle_memory_seconds`
    - `google_compute_instance`: `rhel_licence`
    - `google_compute_instance_from_machine_image`: `boot_disk`
    - `google_compute_instance_from_template`: `boot_disk`
    - `google_compute_instance_group_manager`: `boot_disks`, `second_disks`, `third_disks`, `boot_disks_from_image`, `external_addresses`, `rhel_licence`
    - `google_compute_region_instance_group_manager`: `boot_disks`, `second_disks`, `third_disks`, `boot_disks_from_image`, `external_addresses`, `rhel_licence`
    - `google_compute_reservation`: `extended_memory_hours`, `instance_hours`, `machine_gpu_hours`, `machine_local_ssd`
    - `google_container_cluster`: `default_pool_extended_memory_hours`, `default_pool_instance_hours`, `default_pool_machine_gpu_hours`, `default_pool_machine_local_ssd`
    - `google_container_node_pool`: `extended_memory_hours`, `instance_hours`, `machine_gpu_hours`, `machine_local_ssd`
    - `google_dataproc_cluster`: `worker_vcpu_hours`, `worker_memory_hours`
    - `google_workbench_instance`: `extended_memory_hours`, `instance_hours`, `machine_gpu_hours`, `machine_local_ssd`

The figures of 189 charges are [worked out](../getting-started/estimate.md#figures-nobody-gave).

### Other services

Their types were not compared with a list of the provider's.

| Service | Charges | Types with something that has no price | Charges that ask for a figure | Left out until you give a figure |
| --- | ---: | ---: | ---: | ---: |
| Cloudflare | 31 | 0 | 15 | 6 |
| Vercel | 10 | 0 | 6 | 4 |
| Netlify | 4 | 0 | 2 | 2 |
| Supabase | 9 | 0 | 2 | 5 |
| Neon | 7 | 0 | 1 | 2 |
| MongoDB Atlas | 23 | 0 | 0 | 0 |
| Upstash | 5 | 0 | 2 | 1 |
| Redis Cloud | 3 | 0 | 0 | 0 |
| Snowflake | 2 | 0 | 1 | 1 |
| Databricks | 3 | 0 | 3 | 0 |
| Twingate | 4 | 0 | 0 | 0 |
| Tailscale | 5 | 0 | 0 | 0 |
| Kubernetes | 1 | 0 | 0 | 0 |
| Outside services | 10 | 0 | 7 | 0 |

<!-- End of what `stackweight catalog missing` makes. -->

A type that is missing here but should be in one of the lists, or a price that is wrong, is worth
[a report](../catalog/report-a-price.md).

## Where prices come from

| What | What you see | What you can do |
| --- | --- | --- |
| Google Cloud's price list needs a key for its Billing API | Without the key, nothing on Google Cloud has a price | [Make a key](../deploy/komodo.md#google-cloud-prices), it is free |
| Defender for Cloud and Microsoft Sentinel were not in the copy of Azure's list that the names were checked with. Their names come from notes that others published | The price is found, or the line says that there is no such price | Compare the first estimate with your bill, and give the cost under `services` if the line has no price |
| Entra Domain Services: the name of the service in Azure's list is a guess. Both the old and the new name are asked for | The same | The same |
| Spot prices of AWS are not in its price list and change all day | The line is not priced | Price the on-demand machine in a scenario, or give your average |
| AWS and Azure in China publish no price list | Every line says so | Give your prices under `services` |
| Charges that a region's list lacks. In December 2026 the list of `sa-west-1` lacked 8 of 50 charges that were looked up, and `ap-southeast-6` one cache size | One or two lines without a price | Add them under `services` |
| Two prices fit, and the code doesn't say which: data into MSK Express clusters and out of Kinesis Video Streams | The lower one is taken | Compare with your bill when you send a lot |
| The pages of AWS and Azure could not be read again on 29 December 2026 | Nothing. The [price check](index.md#the-price-lists-as-they-are-pulled) uses the figures read on 24 and 25 December | |

What a bill holds beside prices, such as tax, support plans and discounts, is on the page
[Pricing gaps](../reference/pricing-gaps.md).

## Who sends logs

The code seldom says how much is written to a store of logs, so these figures are assumed, with a wide range:

- A Log Analytics workspace gets 1 GB a month from each machine, whether or not the code installs the agent that sends it.
  The 500 MB a day that Defender for Servers Plan 2 includes for each server are not taken off.
- Microsoft Sentinel is priced by what its workspace takes in. The names of its prices were never compared with a real row.
- VPC flow logs, firewall logs, Cloud NAT logs, and the logs of load balancers and Cloud DNS are priced once they are switched
  on. A log sink is followed to a bucket or a topic, not to BigQuery or another log bucket. Exclusions are not read, and with a
  filter the low end is nothing.
- A machine on Google Cloud or AWS sends no logs unless you give the figure, because the code doesn't show its agent.
- The files that Azure's flow logs and diagnostic settings write to a storage account are part of its assumed 10 GB.

## Costs of a load

| What is wrong | What you see | What you can do |
| --- | --- | --- |
| SQS messages over 64 KB count as one request each | Too few requests | Give `requests_per_month` of the queue |
| DynamoDB and Keyspaces tables whose limits change by a schedule | In 3 of 51 random tables with provisioned capacity the cost was off, once at less than half | Compare the capacity that is shown with the schedule |
| A lifecycle rule of S3 that deletes objects ends the growth only for logs that the stack itself writes | Later months are too dear for a bucket that grows | Give the size that the bucket stays at as `stored_bytes`, without a growth |
| Cross-zone balancing that is switched on at the target group of a network load balancer | The traffic between zones is missing | Switch it on at the load balancer in a scenario |

## Load and scaling

The [benchmarks](index.md#where-it-is-still-off) say how often each of these happens. The largest check is of whole random
systems. In the last round, on commit `91a6f400` of 27 December 2026, 22 of 88 were off in at least one of about 13
figures. On 29 December the 22 were played again: all are still off, by the same figures. The other 66 were not repeated.

| What is wrong | What you see | What you can do |
| --- | --- | --- |
| Two services in a row that each limit their requests, before a full database | Too few failed requests: 7% where a simulator had 28% | In an overload, trust what breaks first and not the share that fails |
| Queue workers that grow in one jump after a spike | Too many workers, and a queue that looks too long | Take it as a warning that the queue builds up, not as its length |
| Database replicas that follow a target | 11 of 38 random RDS clusters were off, with a cost up to 37% too low | Look at the cost at your highest number of replicas too |
| Pods whose CPU stays just under the target of their autoscaler | They are added late or not at all | Lower the target a little in a scenario and see when they come |
| Containers with a CPU limit and few places for requests | Response times that are mostly too long | Take the times near the limit as a warning |
| Clients that stay with their instance, when there are few of them | An even spread, where luck decides in reality | Leave more room than the average asks for |
| Instances that die under load behind a balancer that picks the one with the fewest requests | All 5 random cases were off | Test this one on the real system |
| What nobody describes: locks, garbage collection, slow neighbours | Nothing | Measure one request on the real system and use that time |

## What is read from the code

Stackweight reads code and never asks the cloud. Whatever only the running cloud knows is listed as an unknown, with the reason.

| Format | Not read | More |
| --- | --- | --- |
| Terraform | Terragrunt, `.tofu` files, modules that are not in the folder, data sources that need the cloud | [Unknowns](../getting-started/terraform.md#unknowns) |
| Ansible | Files encrypted with Vault, handlers, lookups that need a live system | [Unknowns](../getting-started/ansible.md#unknowns) |
| CloudFormation and SAM | Values from outside the template. At most 5 MiB a template and 500 stacks an upload | [Unknowns](../getting-started/cloudformation.md#what-stays-unknown-and-what-to-do), [limits](../getting-started/cloudformation.md#limits) |
| CDK | The program itself: run `cdk synth` first | [Unknowns](../getting-started/cdk.md#what-stays-unknown-and-what-to-do) |
| ARM | Names and zones that Azure works out | [Unknowns](../getting-started/azure-arm.md#what-stays-unknown-and-why) |
| Bicep | Names and zones that Azure works out, and environment variables without a default | [Unknowns](../getting-started/bicep.md#what-stays-unknown-and-why) |
| Kubernetes, Helm and Kustomize | What an operator makes, charts that are not in the folder, how long a job takes | [Unknowns](../getting-started/kubernetes.md#what-stays-unknown) |

## Not tried

- **The GitLab template** has not run on a real GitLab yet. Its commands are tested, the pipeline around them is not. If the
  comment doesn't come, [the steps to check](../getting-started/pull-requests.md#when-there-is-no-comment) apply, and an issue
  with the job's log helps.
- **Real invoices.** Prices were compared with pages, lists and [published bills](index.md#published-bills), never with a
  whole invoice of an account.

## The security map

The [security map](../getting-started/security-map.md) is an early version. Whatever it can't settle is shown as "not known" with
the reason, never as closed. The full list is under
[What it does not do yet](../getting-started/security-map.md#what-it-does-not-do-yet), and
[its benchmark](security-map.md) names every case that was wrong at first.

| Cloud | What stays open | Why |
| --- | --- | --- |
| AWS | With cloudg 1.0.2: Block Public Access of a network, conditions in policies, OpenSearch domains with a public address, machines that only IPv6 could reach | Only a newer cloudg writes them down |
| AWS | Who a web firewall lets in when it blocks everybody else | Its rules are not read |
| AWS | What a role may do on an attacker's way | It is cloudg's word: only the network part of a way is checked |
| Azure | The rules of a network manager; with cloudg 1.0.2 also the firewall lists of databases, Redis, Service Bus and Event Hubs | cloudg does not write them down |
| Google Cloud | Groups that were filled by hand, rules for secure tags, countries and address groups; with cloudg 1.0.2 also every firewall policy, every group and the DNS address of a GKE control plane | cloudg does not write them down |
| Azure and Google Cloud | Ways from one resource to the next, and what logs say | Not built yet |
| Azure and Google Cloud | Web application firewalls: what is behind one is shown as open | Not built yet |

Not tried:

- **A real account.** The map was built and tested with made-up accounts, a simulated AWS and made-up logs. No scan of a real
  AWS, Azure or Google Cloud account has been held against it.
- **The scanner without a file system to write to.** Every program in it starts that way in a test. A whole scan was not run so.
- **The full scan.** Prowler, Checkov and Trivy have not run together against an account.
- **What a role may do** was not held against the public practice labs for privilege escalation.
