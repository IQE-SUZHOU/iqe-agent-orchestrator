Monitor
Input

Output


Triage
Input

Output



4b_reproduction 
Input
{
        "orchestrator": {
                "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
                "msg_type": "command",
                "schema": "v1",
                "produced_at": "2026-11-27T09:12:03Z",
                "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
                "sub_task_id": "sub-01J8Z6K2Q1",
                "data_source": "monitor",
                "step_id": "t1",
                "attempt": 1,
                "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
                "ttl_ms": 900000
        },
        "agent": {
                "case_id": "demo-117522-mode1-reset",
                "task_id": 11752201,
                "trace_id": "demo-trace-001",
                "gate1_decision": "proceed_to_reproduction",
                "job": {
                        "ci_system": "jenkins",
                        "job_id": "117522",
                        "job_url": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
                },
                "test": {
                        "suite": "ras",
                        "name": "mode1_reset",
                        "failure_signature": "dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data"
                },
                "environment": {
                        "gpu": "Navi31",
                        "os": "Ubuntu 24.04.5 LTS",
                        "kernel": "7.0.0-44-generic",
                        "driver_build": "11017"
                },
                "evidence_refs": [{
                        "type": "original_case_log",
                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
                }]
        }
}
Output
{
        "orchestrator": {
                "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
                "msg_type": "result",
                "schema": "v1",
                "produced_at": "2026-11-27T09:12:03Z",
                "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
                "sub_task_id": "sub-01J8Z6K2Q1",
                "data_source": "reproduction_agent",
                "step_id": "t1",
                "attempt": 1,
                "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
                "ttl_ms": 900000
        },
        "agent": {
                "case_id": "demo-117522-mode1-reset",
                "task_id": 11752201,
                "trace_id": "demo-trace-001",
                "status": "success",
                "verdict": "reproduced",
                "execution": {
                        "job_id": "mock-rerun-001"
                },
                "actual_environment": {
                        "gpu": "Navi31",
                        "kernel": "7.0.0-44-generic",
                        "node": null,
                        "os": null,
                        "vbios": null
                },
                "evidence_refs": [{
                        "type": "mock_rerun_log",
                        "uri": "mock://reruns/001/case.log"
                }],
                "next_action": "proceed_to_7b",
                "original_failure": {
                        "job": {
                                "ci_system": "jenkins",
                                "job_id": "117522",
                                "job_url": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
                        },
                        "test": {
                                "suite": "ras",
                                "name": "mode1_reset",
                                "failure_signature": "dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
                                "failed_round": 6,
                                "planned_cycles": 20
                        },
                        "environment": {
                                "node": "navi31-10",
                                "gpu": "Navi31",
                                "device_id": "744c",
                                "vbios": "113-D7120101-003",
                                "os": "Ubuntu 24.04.5 LTS",
                                "kernel": "7.0.0-44-generic"
                        },
                        "software": {
                                "driver_branch": "dev/dkms-7.2",
                                "dkms_build": "11017",
                                "driver_commit": "57d6ea50cc4de7a4133061dee7ea45bfbfaa4118",
                                "driver_version": "7.2.0.0",
                                "dkms_package": "7.2.5-2437048.24.04",
                                "unified_build": "104212",
                                "umd_build": "2437056",
                                "kmd_build": "2437048",
                                "therock_version": "10.3.0",
                                "test_project_branch": "master",
                                "test_project_commit": null
                        },
                        "evidence_refs": [{
                                        "type": "TEST_LOG",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
                                },
                                {
                                        "type": "TEST_PLAN",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/test-plan.yaml"
                                },
                                {
                                        "type": "SOFTWARE_SNAPSHOT",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/sw_info.csv"
                                },
                                {
                                        "type": "HARDWARE_SNAPSHOT",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/hw_info.csv"
                                }
                        ]
                },
                "actual_software": {
                        "driver_version": null,
                        "driver_commit": null,
                        "dkms_build": null,
                        "rocm_version": null,
                        "container_image_digest": null
                }
        }
}


7b-ticketing
Input
{
        "orchestrator": {
                "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
                "msg_type": "command",
                "schema": "v1",
                "produced_at": "2026-11-27T09:12:03Z",
                "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
                "sub_task_id": "sub-01J8Z6K2Q1",
                "data_source": "reproduction_agent",
                "step_id": "t1",
                "attempt": 1,
                "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
                "ttl_ms": 900000
        },
        "agent": {
                "case_id": "demo-117522-mode1-reset",
                "task_id": 11752202,
                "trace_id": "demo-trace-001",
                "draft_id": null,
                "reviewer_feedback": null,
                "verdict": "reproduced",
                "execution": {
                        "job_id": "mock-rerun-001"
                },
                "actual_environment": {
                        "gpu": "Navi31",
                        "kernel": "7.0.0-44-generic",
                        "node": null,
                        "os": null,
                        "vbios": null
                },
                "evidence_refs": [{
                        "type": "mock_rerun_log",
                        "uri": "mock://reruns/001/case.log"
                }],
                "original_failure": {
                        "job": {
                                "ci_system": "jenkins",
                                "job_id": "117522",
                                "job_url": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
                        },
                        "test": {
                                "suite": "ras",
                                "name": "mode1_reset",
                                "failure_signature": "dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
                                "failed_round": 6,
                                "planned_cycles": 20
                        },
                        "environment": {
                                "node": "navi31-10",
                                "gpu": "Navi31",
                                "device_id": "744c",
                                "vbios": "113-D7120101-003",
                                "os": "Ubuntu 24.04.5 LTS",
                                "kernel": "7.0.0-44-generic"
                        },
                        "software": {
                                "driver_branch": "dev/dkms-7.2",
                                "dkms_build": "11017",
                                "driver_commit": "57d6ea50cc4de7a4133061dee7ea45bfbfaa4118",
                                "driver_version": "7.2.0.0",
                                "dkms_package": "7.2.5-2437048.24.04",
                                "unified_build": "104212",
                                "umd_build": "2437056",
                                "kmd_build": "2437048",
                                "therock_version": "10.3.0",
                                "test_project_branch": "master",
                                "test_project_commit": null
                        },
                        "evidence_refs": [{
                                        "type": "TEST_LOG",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
                                },
                                {
                                        "type": "TEST_PLAN",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/test-plan.yaml"
                                },
                                {
                                        "type": "SOFTWARE_SNAPSHOT",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/sw_info.csv"
                                },
                                {
                                        "type": "HARDWARE_SNAPSHOT",
                                        "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/hw_info.csv"
                                }
                        ]
                },
                "actual_software": {
                        "driver_version": null,
                        "driver_commit": null,
                        "dkms_build": null,
                        "rocm_version": null,
                        "container_image_digest": null
                }
        }
}
Output
{
        "orchestrator": {
                "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
                "msg_type": "result",
                "schema": "v1",
                "produced_at": "2026-11-27T09:12:03Z",
                "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
                "sub_task_id": "sub-01J8Z6K2Q1",
                "data_source": "reproduction_agent",
                "step_id": "t1",
                "attempt": 1,
                "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
                "ttl_ms": 900000
        },
        "agent": {
                "case_id": "demo-117522-mode1-reset",
                "task_id": 11752202,
                "trace_id": "demo-trace-001",
                "draft_id": "draft-demo-117522-mode1-reset-001",
                "root_cause": {
                        "status": "NA",
                        "source": "NA",
                        "summary": "NA",
                        "issue_domain": "NA",
                        "component": "NA",
                        "regression": {
                                "is_regression": null,
                                "guilty_commit": "NA"
                        },
                        "ownership": {
                                "triage_category": "NA",
                                "triage_assignment": "NA",
                                "developer": "NA"
                        }
                },
                "duplicate_check": {
                        "jira": {
                                "search_status": "not_run",
                                "candidates": []
                        },
                        "azure_devops": {
                                "search_status": "not_run",
                                "candidates": []
                        }
                },
                "drafts": {
                        "jira": {
                                "project": null,
                                "issue_type": "Defect",
                                "summary": "[Navi31][RAS] dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data during mode1_reset",
                                "description": {
                                        "affected_platforms": "Navi31 observed in Jenkins #117522.",
                                        "environment": "Ubuntu 24.04.5 LTS, kernel 7.0.0-44-generic, DKMS dev/dkms-7.2 build 11017.",
                                        "manual_reproduction": null,
                                        "observed_result": "The original mode1_reset log shows: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data. Round 6 of 20 planned cycles.",
                                        "regression_evidence": null,
                                        "jenkins_link": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
                                },
                                "labels": [],
                                "program": "Navi31",
                                "targeted_asic": null,
                                "severity": null,
                                "regression": null,
                                "sw_blocker": null,
                                "triage_category": null,
                                "triage_assignment": null,
                                "reporter": null,
                                "assignee": null
                        },
                        "azure_devops": {
                                "template_ref": null,
                                "fields": {
                                        "System.WorkItemType": "Bug",
                                        "System.TeamProject": null,
                                        "System.Title": "[RAS][Navi31][DKMS 11017] mode1_reset: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
                                        "System.AreaPath": null,
                                        "System.IterationPath": null,
                                        "System.AssignedTo": null,
                                        "Microsoft.VSTS.Common.Priority": null,
                                        "Microsoft.VSTS.Common.Severity": null,
                                        "Custom.JiraKey": null,
                                        "Microsoft.VSTS.TCM.ReproSteps": {
                                                "testcase": "ras / mode1_reset",
                                                "driver_install_command": null,
                                                "test_command": null,
                                                "planned_cycles": 20,
                                                "observed_result": "Round 6: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
                                                "jenkins_run": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/",
                                                "case_log": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log",
                                                "regression_evidence": null
                                        },
                                        "Microsoft.VSTS.TCM.SystemInfo": {
                                                "node": "[REDACTED_NODE]",
                                                "asic": "Navi31",
                                                "linux_distribution": "Ubuntu 24.04.5 LTS",
                                                "kernel": "7.0.0-44-generic",
                                                "driver_branch": "dev/dkms-7.2",
                                                "dkms_build": "11017"
                                        }
                                }
                        }
                },
                "recommendation": "create",
                "evidence_refs": [{
                                "type": "original_case_log",
                                "uri": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
                        },
                        {
                                "type": "mock_rerun_log",
                                "uri": "mock://reruns/001/case.log"
                        }
                ]
        }
}


6a Reviewer Agent(Fix Validation)
Input
{
  "orchestrator": {
    "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
    "msg_type": "command",
    "schema": "v1",
    "produced_at": "2026-12-03T01:59:00Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "monitor",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
    "ttl_ms": 900000
  },
  "agent": {
    "case_id": "case-123",
    "loop_seq": 1,
    "failure": {
      "summary": "The timeout test fails; the expected result is completion within the configured timeout.",
      "baseline_commit_id": "1111111111111111111111111111111111111111",
      "environment": {
        "os": "Linux test image v1",
        "build": "build-before-fix"
      },
      "evidence": [
        {
          "id": "failure-log-01",
          "type": "failure_log",
          "description": "Original Jenkins failure diagnostic output",
          "content": "FAIL timeout-test: calculated timeout is 100 ms; configured timeout is 1000 ms."
        }
      ]
    },
    "remediation": {
      "summary": "Correct the timeout conversion multiplier",
      "repository_url": "https://github.com/example/iqe-example",
      "fix_branch": "codex/timeout-fix",
      "base_commit_id": "1111111111111111111111111111111111111111",
      "fix_commit_id": "2222222222222222222222222222222222222222",
      "rationale": "The patch changes the conversion multiplier from 100 to 1000, matching the configured duration.",
      "evidence": [
        {
          "id": "patch-01",
          "type": "diff",
          "description": "Complete illustrative patch against the base commit",
          "content": "--- a/src/timeout.ts\n+++ b/src/timeout.ts\n@@ -1 +1 @@\n-export const toMs = (seconds: number) => seconds * 100;\n+export const toMs = (seconds: number) => seconds * 1000;\n"
        }
      ]
    },
    "verification": {
      "tested_commit_id": "2222222222222222222222222222222222222222",
      "test_run_id": "verification-run-456",
      "environment": {
        "os": "Linux test image v1",
        "build": "build-with-fix"
      },
      "tests": [
        {
          "name": "Original timeout test",
          "command": "npm test -- timeout-test",
          "expected_result": "Configured one-second timeout converts to 1000 ms and the test passes.",
          "observed_result": "Conversion returned 1000 ms; the test passed.",
          "result": "pass",
          "evidence_refs": [
            "test-log-01"
          ]
        }
      ],
      "evidence": [
        {
          "id": "test-log-01",
          "type": "test_log",
          "description": "Verification of the original failing test",
          "content": "PASS timeout-test: configured 1 s; calculated 1000 ms."
        }
      ]
    }
  }
}
Output
{
  "orchestrator": {
    "msg_id": "01JBQ8ZM6Q4R2T8V0W3X5Y7Z9A",
    "msg_type": "result",
    "schema": "v1",
    "produced_at": "2026-12-03T02:03:00Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "review",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1"
  },
  "agent": {
    "verdict": "needs_info",
    "reason_code": "insufficient_evidence",
    "requested_info": [
      "Run zero and fractional timeout boundary tests on the proposed fix revision and provide commands, results, and logs."
    ],
    "checks": {
      "patch_traceability": {
        "status": "pass",
        "reason": "The verification commit matches the proposed fix commit.",
        "evidence_refs": [
          "patch-01",
          "test-log-01"
        ]
      },
      "original_failure_resolution": {
        "status": "pass",
        "reason": "The original failing test passes at the fix revision.",
        "evidence_refs": [
          "test-log-01"
        ]
      },
      "regression_coverage": {
        "status": "missing",
        "reason": "Gate 6a identifies zero and fractional timeout boundaries as requiring additional evidence.",
        "evidence_refs": [
          "patch-01"
        ]
      },
      "evidence_consistency": {
        "status": "pass",
        "reason": "Supplied logs and patch agree on the conversion and tested revision.",
        "evidence_refs": [
          "failure-log-01",
          "patch-01",
          "test-log-01"
        ]
      }
    }
  }
}


8b Reviewer Agent(Ticket Quality)
Input
{
  "orchestrator": {
    "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
    "msg_type": "result",
    "schema": "v1",
    "produced_at": "2026-11-27T09:12:03Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "ticket_agent",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
    "ttl_ms": 900000
  },
  "agent": {
    "case_id": "demo-117522-mode1-reset",
    "task_id": 11752202,
    "trace_id": "demo-trace-001",
    "draft_id": "draft-demo-117522-mode1-reset-001",
    "root_cause": {
      "status": "confirmed",
      "source": "mock_regression_agent",
      "summary": "The issue is caused by a regression in the AMDGPU DKMS kernel driver GPU recovery path.",
      "issue_domain": "dkms_kernel_driver",
      "component": "amdgpu_dm",
      "regression": {
        "is_regression": true,
        "guilty_commit": "mock-bad-commit"
      },
      "ownership": {
        "triage_category": "Kernel Driver",
        "triage_assignment": "AMDGPU Display",
        "developer": "mock-developer"
      }
    },
    "duplicate_check": {
      "jira": {
        "search_status": "not_run",
        "candidates": []
      },
      "azure_devops": {
        "search_status": "not_run",
        "candidates": []
      }
    },
    "drafts": {
      "jira": {
        "project": null,
        "issue_type": "Defect",
        "summary": "[Navi31][RAS] dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data during mode1_reset",
        "description": {
          "affected_platforms": "Navi31 observed in Jenkins #117522.",
          "environment": "Ubuntu 24.04.5 LTS, kernel 7.0.0-44-generic, DKMS dev/dkms-7.2 build 11017.",
          "manual_reproduction": null,
          "observed_result": "The original mode1_reset log shows: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data. Round 6 of 20 planned cycles.",
          "regression_evidence": null,
          "jenkins_link": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
        },
        "labels": [],
        "program": "Navi31",
        "targeted_asic": null,
        "severity": null,
        "regression": null,
        "sw_blocker": null,
        "triage_category": null,
        "triage_assignment": null,
        "reporter": null,
        "assignee": null
      },
      "azure_devops": {
        "template_ref": null,
        "fields": {
          "System.WorkItemType": "Bug",
          "System.TeamProject": null,
          "System.Title": "[RAS][Navi31][DKMS 11017] mode1_reset: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
          "System.AreaPath": null,
          "System.IterationPath": null,
          "System.AssignedTo": null,
          "Microsoft.VSTS.Common.Priority": null,
          "Microsoft.VSTS.Common.Severity": null,
          "Custom.JiraKey": null,
          "Microsoft.VSTS.TCM.ReproSteps": {
            "testcase": "ras / mode1_reset",
            "driver_install_command": null,
            "test_command": null,
            "planned_cycles": 20,
            "observed_result": "Round 6: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
            "jenkins_run": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/",
            "case_log": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log",
            "regression_evidence": null
          },
          "Microsoft.VSTS.TCM.SystemInfo": {
            "node": "[REDACTED_NODE]",
            "asic": "Navi31",
            "linux_distribution": "Ubuntu 24.04.5 LTS",
            "kernel": "7.0.0-44-generic",
            "driver_branch": "dev/dkms-7.2",
            "dkms_build": "11017"
          }
        }
      }
    },
    "recommendation": "create",
    "evidence_refs": [
      {
        "type": "original_case_log",
        "uri": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
      },
      {
        "type": "mock_rerun_log",
        "uri": "mock://reruns/001/case.log"
      }
    ]
  }
}
Output
{
  "orchestrator": {
    "msg_id": "01JBQ8ZK4M2N7P3R5S6T8V9W0X",
    "msg_type": "result",
    "schema": "v1",
    "produced_at": "2026-11-27T09:12:03Z",
    "task_id": "01JBQ8ZJ0R6T2V4W6X8Y0Z2A4B",
    "sub_task_id": "sub-01J8Z6K2Q1",
    "data_source": "ticket_agent",
    "step_id": "t1",
    "attempt": 1,
    "idempotency_key": "sub-01J8Z6K2Q1:t1:1",
    "ttl_ms": 900000
  },
  "agent": {
    "case_id": "demo-117522-mode1-reset",
    "task_id": 11752202,
    "trace_id": "demo-trace-001",
    "draft_id": "draft-demo-117522-mode1-reset-001",
    "verdict": "approve",
    "reason_code": "ok",
    "evidences": 2,
    "loop_seq": 1,
    "root_cause": {
      "status": "confirmed",
      "source": "mock_regression_agent",
      "summary": "The issue is caused by a regression in the AMDGPU DKMS kernel driver GPU recovery path.",
      "issue_domain": "dkms_kernel_driver",
      "component": "amdgpu_dm",
      "regression": {
        "is_regression": true,
        "guilty_commit": "mock-bad-commit"
      },
      "ownership": {
        "triage_category": "Kernel Driver",
        "triage_assignment": "AMDGPU Display",
        "developer": "mock-developer"
      }
    },
    "duplicate_check": {
      "jira": {
        "search_status": "not_run",
        "candidates": []
      },
      "azure_devops": {
        "search_status": "not_run",
        "candidates": []
      }
    },
    "drafts": {
      "jira": {
        "project": null,
        "issue_type": "Defect",
        "summary": "[Navi31][RAS] dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data during mode1_reset",
        "description": {
          "affected_platforms": "Navi31 observed in Jenkins #117522.",
          "environment": "Ubuntu 24.04.5 LTS, kernel 7.0.0-44-generic, DKMS dev/dkms-7.2 build 11017.",
          "manual_reproduction": null,
          "observed_result": "The original mode1_reset log shows: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data. Round 6 of 20 planned cycles.",
          "regression_evidence": null,
          "jenkins_link": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/"
        },
        "labels": [],
        "program": "Navi31",
        "targeted_asic": null,
        "severity": null,
        "regression": null,
        "sw_blocker": null,
        "triage_category": null,
        "triage_assignment": null,
        "reporter": null,
        "assignee": null
      },
      "azure_devops": {
        "template_ref": null,
        "fields": {
          "System.WorkItemType": "Bug",
          "System.TeamProject": null,
          "System.Title": "[RAS][Navi31][DKMS 11017] mode1_reset: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
          "System.AreaPath": null,
          "System.IterationPath": null,
          "System.AssignedTo": null,
          "Microsoft.VSTS.Common.Priority": null,
          "Microsoft.VSTS.Common.Severity": null,
          "Custom.JiraKey": null,
          "Microsoft.VSTS.TCM.ReproSteps": {
            "testcase": "ras / mode1_reset",
            "driver_install_command": null,
            "test_command": null,
            "planned_cycles": 20,
            "observed_result": "Round 6: dc_dmub_srv_log_diagnostic_data: DMCUB error - collecting diagnostic data",
            "jenkins_run": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/",
            "case_log": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log",
            "regression_evidence": null
          },
          "Microsoft.VSTS.TCM.SystemInfo": {
            "node": "[REDACTED_NODE]",
            "asic": "Navi31",
            "linux_distribution": "Ubuntu 24.04.5 LTS",
            "kernel": "7.0.0-44-generic",
            "driver_branch": "dev/dkms-7.2",
            "dkms_build": "11017"
          }
        }
      }
    },
    "review": {
      "verdict": "support",
      "reason_code": "ok",
      "jira": {
        "findings": {
          "root_cause": {
            "status": "confirmed",
            "description": "...."
          },
          "priority": {
            "status": "match",
            "description": "....."
          },
          "assignee": {
            "status": "unknown",
            "description": ".....。"
          }
        }
      },
      "azure_devops": {
        "findings": {
          "root_cause": {
            "status": "confirmed",
            "description": "...."
          },
          "priority": {
            "status": "match",
            "description": "....."
          },
          "assignee": {
            "status": "unknown",
            "description": ".....。"
          }
        }
      },
      "agent_output": {
        "text": "```.....``"
      },
      "evidence_refs": [
        {
          "type": "original_case_log",
          "uri": "http://[REDACTED_IP]:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
        },
        {
          "type": "mock_rerun_log",
          "uri": "mock://reruns/001/case.log"
        }
      ]
    }
  }
}

9 Reporting Agent
Input
还不确定

Output
{
  "stage": "reporting",
  "status": "ok",
  "output": {
    "case_id": "case-01J8Z6K2Q1",
    "day": "2026-11-27",
    "report_md": "# RSL-41742 | GPU reset 成功后 memset 提交失败：amdgpu_vm_pde_update WARN 与 dispatch EINVAL\n\n> 工单已关闭（2026-11-11） · 验证状态：部分验证 · 风险等级：低\n\n| 项目 | 内容 |\n| :--- | :--- |\n| 路由 | external |\n| 平台 / 环境 | Navi44-XL / Ubuntu 24.04 HWE / kernel 7.0.0-31-generic |\n| 驱动 / 工具 | DKMS 10992 / IGT 2.6-gb91fe3bd6 |\n| 测试子用例 | igt@amdgpu/amd_dispatch@amdgpu-reset-test-gfx-with-ip-gfx-and-compute@amdgpu-reset-gfx-compute |\n| 结果 | FAIL；Jenkins UNSTABLE；严重级别 P1 |\n| 流水线 | PIPE-20261002-0005（Jenkins 失败触发，completed） |\n| QA Gate | Gate 1 通过；Gate 2 未执行；Gate 3 有条件通过 |\n\n## 1. 事件概览\n\nGPU reset(19) 报告成功后，amdgpu_memset_dispatch_test() 在 amd_dispatch.c:207 因 dispatch 返回 -EINVAL（-22）失败，同一内核日志出现 amdgpu_vm_pde_update WARN。失败发生在 reset 后的命令提交与 VM 页表更新路径，属于外部软件问题，最终经 Azure DevOps #41742 关闭。\n\n## 2. 问题摘要\n\n- 目标动态子用例 FAIL（1.636s），Jenkins 结果 UNSTABLE。[E14][E24]\n- reset 成功后立即出现 WARN，调用栈包含 amdgpu_vm_update_pdes 与 amdgpu_cs_ioctl。[E24][E2]\n- 用户态 dispatch 返回 EINVAL，与 WARN 同时出现，影响 reset 后的正常命令提交。[E2]\n\n## 3. 复现与证据\n\n原始复现来自 Jenkins #116207（Navi44-XL，内核 7.0.0-31-generic，DKMS 10992，IGT 2.6-gb91fe3bd6）：\n\n```text\n[205.189012] amdgpu 0000:03:00.0: GPU reset(19) succeeded!\n[205.189797] WARNING: amd/amdgpu/amdgpu_vm_pt.c:664 at amdgpu_vm_pde_update+0x111/0x120 [amdgpu], CPU#6: amd_dispatch/14026\n[205.190750] amdgpu_vm_update_pdes+0xfe/0x1e0 [amdgpu]\n[205.190935] amdgpu_cs_ioctl+0x1f34/0x2d40 [amdgpu]\n```\n\n补充实验：同机、同固件、同一 IGT 二进制下，反向应用候选改动 ffd6e4ae 后仍返回 98，并出现相同 -EINVAL 与 WARN，未支持该候选作为有效修复。[E4]\n\n修复后验证：Jenkins #116425 / DKMS 10996 上同一动态子用例 SUCCESS（1.860s），原 WARN 签名消失；但内核升级至 7.0.0-42，IGT 版本同时变化。[E11]\n\n## 4. 根因分析\n\n- 根因状态：confirmed（维护者归因）。\n- 回归补丁：drm/amdgpu: Add second-level trap handler infrastructure。[E6]\n- 处置：通过 Gerrit 4430 回退该补丁。[E5]\n- 回归判定：is_regression=true，类型 driver_patch_regression，置信度 0.85；另一候选 ffd6e4ae 的回退实验无效。[E4]\n- 边界说明：首个引入提交与首个包含回退的构建未证实；内核与 IGT 同时变化导致回退效果无法单独归因。\n\n## 5. 修复与验证状态\n\n- 工单：Azure DevOps #41742，状态 Done，关闭时间 2026-11-11T07:14:33.93Z。[E8]\n- 验证：partially_verified。DKMS 10996 上子用例恢复成功、原 WARN 消失，但验证环境同时变化，不能完全证明 Gerrit 4430 的效果。[E11]\n- QA Gate 3：有条件通过（approved_with_conditions），质量分 0.85。\n\n## 6. 残余风险与未闭环事项\n\n**残余风险**\n\n- DKMS 10996 验证同时变化内核与 IGT，无法单独证明 Gerrit 4430 回退的效果。\n- 首个引入提交与首个包含回退的构建未证实。\n- IGT 综合结果仍为 dmesg-warn，存在 P-state switching、gfxhub page fault 等残余消息。\n\n**未闭环事项**\n\n- 固定内核与 IGT，复验 Gerrit 4430 回退。\n- 确认首个 bad / good 构建。\n- 单独跟踪残余 dmesg-warn 消息。\n\n## 7. 流水线旅程与质量门\n\n- 1 Monitor：失败发现与 dmesg / 测试结果显示采集（success）。\n- 2 Triage：分类 software / driver，候选根因定位到 reset 后提交路径（success）。\n- 3 Triage Reviewer：Gate 1 通过（success）。\n- 4b Repro & Verification：原始复现与 3 组实验（success）。\n- 5b Regression Check：回归矩阵与维护者归因（success）。\n- 6c Regression Agent：回归确认（success）。\n- 7b Ticketing：关闭既有 Azure DevOps 工单（success）。\n- 8b Ticket Reviewer：Gate 3 有条件通过（success）。\n- 9 Reporting Agent：本报告。\n\n## 8. 指标快照\n\n| 指标 | 数值 |\n| :--- | :--- |\n| 流水线时长 | 39 天 16 小时 44 分钟 |\n| MTTT | 30 分钟 |\n| MTTR | 39 天 16 小时 44 分钟 |\n| 验证耗时 | 38 天 21 小时 30 分钟 |\n\n## 9. 证据登记表\n\n| 证据 | 来源 | 是否引用 |\n| :--- | :--- | :--- |\n| E2 | Azure rev 10 · ReproSteps / Actual Result | 是 |\n| E4 | Azure 评论 12219305 | 是 |\n| E5 | Azure 评论 12222407 | 是 |\n| E6 | Azure 评论 12221069 | 是 |\n| E8 | Azure rev 10 · System.State / ClosedDate | 是 |\n| E11 | Jenkins #116425 console / sw_info.csv / 逐用例 IGT JSON | 是 |\n| E14 | Jenkins #116207 build description / 逐用例结果 | 是 |\n| E24 | Jenkins #116207 归档 dmesg | 是 |\n",
    "metrics": {
      "ttr_min": 42
    }
  }
}