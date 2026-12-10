{
  "input": {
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
      "evidence_refs": [
        {
          "type": "original_case_log",
          "uri": "http://<jenkins-host>:8080/job/amd-staging-dkms-sustaining-dGPU/job/daily-test/job/bare-metal-pro-gfx/117522/artifact/suites/ras/logs/test_mode1_reset.log"
        }
      ]
    }
  },
  "output": {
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
      "evidence_refs": [
        {
          "type": "mock_rerun_log",
          "uri": "mock://reruns/001/case.log"
        }
      ],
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
        "evidence_refs": [
          {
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
}
