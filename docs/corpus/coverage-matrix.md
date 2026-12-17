

\# OpsPilot Kubernetes Knowledge Coverage Matrix



Version: 1.0

Status: Initial source scope

Target Kubernetes versions: v1.36 and v1.37



\## 1. Purpose



This matrix defines the official documentation coverage for the

OpsPilot Kubernetes RAG system.



The goal is to support investigation of different Kubernetes

incidents, not only a fixed list of error messages.



\## 2. Official documentation source



Repository:



https://github.com/kubernetes/website



Pinned source references:



\- Kubernetes v1.36: snapshot-initial-v1.36

\- Kubernetes v1.37: snapshot-initial-v1.37



Content root:



content/en/docs/



Primary source format: Markdown (.md)



\## 3. Knowledge domains



| Domain | Main concepts | Incident examples |

|---|---|---|

| Workloads and containers | Pods, Deployments, StatefulSets, container lifecycle, images, init containers | CrashLoopBackOff, ImagePullBackOff, container restarts |

| Scheduling and resources | Scheduler, CPU, memory, requests, limits, taints, quotas, eviction | Pending, FailedScheduling, OOMKilled |

| Networking and services | Pod networking, Services, DNS, Ingress, NetworkPolicies | DNS failure, unavailable Service, networking errors |

| Storage | Volumes, PersistentVolumes, PVCs, StorageClasses | PVC Pending, failed volume mount, provisioning errors |

| Configuration | ConfigMaps, Secrets, environment variables, probes | Missing configuration, invalid settings, probe failures |

| Security and permissions | RBAC, ServiceAccounts, security contexts, Pod Security | Forbidden, unauthorized, permission errors |

| Nodes and cluster | Nodes, kubelet, cluster architecture, cluster administration | NodeNotReady, node pressure, cluster component problems |

| Monitoring and debugging | Logs, Events, application debugging, cluster debugging | Missing logs, failed probes, unexplained restarts |



\## 4. Initial source discovery scope



For each Kubernetes version, discover Markdown documents

under these approved repository paths:



1\. content/en/docs/concepts/

2\. content/en/docs/tasks/debug/

3\. content/en/docs/tasks/configure-pod-container/

4\. content/en/docs/tasks/administer-cluster/

5\. content/en/docs/reference/access-authn-authz/



Only files ending in .md are selected in this initial phase.



The discovery program must preserve the original repository

path and the source version.



Do not download the entire repository.



Do not download images, themes, website assets or unrelated files.



\## 5. Version isolation



Each source document must retain:



\- Kubernetes version

\- Exact Git source reference

\- Original source path

\- Original source URL

\- Local file path

\- Document title

\- Content hash

\- Retrieval timestamp



Documents from v1.36 and v1.37 must remain separate,

even when their contents are identical.



A document must never be assigned to a different

Kubernetes version from its actual source reference.



\## 6. Source format policy



Primary:

\- Official Markdown source files.



Fallback:

\- Official versioned HTML pages when the corresponding

&#x20; Markdown source is unavailable.



Supplementary formats:

\- Official YAML and JSON technical references where useful.

\- PDF only when a suitable authoritative source exists

&#x20; exclusively in PDF format.



Never replace original sources with generated explanations.



\## 7. Separate ecosystem documentation



The core Kubernetes corpus does not automatically explain

every implementation-specific problem.



Additional official documentation may be required for:



\- CNI plugins such as Cilium or Calico.

\- Container runtimes such as containerd or CRI-O.

\- CSI storage drivers.

\- CoreDNS.

\- Ingress controllers.

\- Gateway API implementations.

\- Cloud-provider integrations.



These sources must be stored in separate source groups,

with their own product, component and version metadata.



Do not present third-party documentation as official

Kubernetes documentation.



\## 8. Unknown incident policy



When an exact error message is not found:



1\. Search for the exact error and technical keywords.

2\. Search semantically for related Kubernetes concepts.

3\. Search broader official troubleshooting guidance.

4\. Check whether the issue belongs to an external component.

5\. Request additional operational evidence when needed.

6\. Abstain from confirming a root cause when documentation

&#x20;  and evidence do not support it.



A missing exact error name does not automatically mean

the knowledge base is incomplete.



\## 9. Evaluation requirements



Evaluate:



\- Coverage across the eight domains.

\- Version isolation.

\- Recall@k.

\- Precision@k.

\- MRR.

\- nDCG@10.

\- Source and citation correctness.

\- Retrieval behavior for unfamiliar incidents.

\- Abstention when relevant support is missing.



Do not declare RAG complete merely because it returns

some documents.



\## 10. Current status



\- Initial Pod Lifecycle Markdown acquisition: completed.

\- v1.36 and v1.37 source separation: tested.

\- Manifest validation: 10 tests passed.

\- EQG contracts: 25 tests passed.

\- Broad source discovery: pending.

\- Full documentation acquisition: pending.

\- Document processing: pending.

\- Chunking and embeddings: pending.

\- Retrieval and evaluation: pending.



