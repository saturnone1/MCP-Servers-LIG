# 다중 사용자 원격 MCP 번들

폐쇄망 Kubernetes에 Confluence, GitLab, Kubernetes, Harbor, XWiki MCP를 배포하고 여러 외부 PC가 동시에 사용하도록 구성합니다. Gateway Bearer 인증을 거쳐 접속합니다. GitLab은 요청별 개인 토큰을 사용할 수 있으며, 다른 백엔드는 운영자가 지정한 서비스 계정 권한을 사용합니다.

## 구조

```text
외부 MCP 클라이언트
  └─ HTTP :30080 (Gateway Bearer 인증)
       ↓
Windows portproxy → WSL Kubernetes NodePort
       ↓
mcp-access-gateway (연결 프록시, 공통 감사 로그)
  ├─ /confluence/mcp → mcp-confluence → 공용 Confluence 자격증명
  ├─ /gitlab/mcp     → mcp-gitlab     → 공용 GitLab 토큰
  ├─ /kubernetes/mcp → 공식 Kubernetes MCP → 기본 view 권한
  ├─ /harbor/mcp     → mcp-harbor     → 공용 Harbor 계정
  └─ /xwiki/mcp      → xwiki-mcp      → 공용 XWiki 토큰
```

`MCP_GATEWAY_API_KEY`에 32자 이상의 무작위 키를 설정해야 Gateway가 시작됩니다. 각 클라이언트의 `Authorization: Bearer ...` 헤더로 인증하며 이 키는 백엔드에 전달하지 않습니다. 감사 로그의 `shared`는 개인 신원이 아닌 Gateway 서비스 계정을 뜻합니다. 외부 접속에는 HTTPS 종료 프록시를 사용하십시오.

기본 설정은 Confluence/GitLab/Harbor 쓰기 비활성, Kubernetes `view` 및 읽기 전용, XWiki 삭제 비활성입니다. 필요한 쓰기 기능과 Kubernetes ClusterRole은 `values.yaml`에서 명시적으로 선택합니다. XWiki의 나머지 권한은 계정 권한으로 제한합니다.

## 포함 이미지

- `mcp-access-gateway:1.0.0`
- `mcp-confluence-shared:1.0.0`
- `mcp-gitlab-shared:1.0.0`
- `kubernetes-mcp-server:v0.0.67`
- `mcp-harbor-shared:1.0.0`
- `xwiki-mcp:v20260810-3`

## 공용 자격증명

`shared-secret.example.yaml`을 복사해 Gateway 키와 필요한 서비스의 자격증명을 입력합니다. 사용하지 않는 Confluence 인증 방식의 값은 빈 문자열로 둡니다. 서비스 자격증명은 Gateway 접근이 허용된 클라이언트가 공유합니다. GitLab의 `X-GitLab-Token` 요청 헤더는 GitLab 경로에만 전달되며, 생략하면 설정된 공용 토큰을 사용합니다. 공용 `GITLAB_TOKEN`을 비워 두면 모든 GitLab 요청에 개인 토큰이 필요합니다. GitLab MCP는 요청별 토큰 격리를 위해 stateless HTTP를 사용합니다.

```powershell
Copy-Item .\shared-secret.example.yaml .\remote-mcp-shared.secret.yaml
```

## 이미지 반입과 설치

Harbor를 이용하는 경우:

```powershell
.\Push-RemoteMcpImages.ps1 -Registry harbor.internal/mcp
```

K3s containerd에 직접 반입하는 경우:

```bash
chmod +x ./Import-RemoteMcpImagesToK3s.sh
./Import-RemoteMcpImagesToK3s.sh
```

`helm/values.yaml`에서 서비스 URL과 허용 CIDR을 환경에 맞게 수정한 뒤 설치합니다. 아래 스크립트는 네임스페이스와 Secret을 적용하고, Secret 변경이 실행 중인 Pod에 반영되도록 매번 안전한 롤링 재시작을 수행합니다.

```powershell
.\Deploy-RemoteMcp.ps1
```

Windows 관리자 PowerShell에서 WSL NodePort를 LAN에 연결합니다. WSL IP가 바뀌면 다시 실행합니다.

```powershell
.\Enable-WslMcpLanPort.ps1 -Distribution Ubuntu -Port 30080
```

## 클라이언트 주소

모든 주소에 Gateway 인증 헤더를 등록합니다. GitLab에 개인 토큰을 사용할 때만 `X-GitLab-Token`을 추가합니다. 아래 자리표시자는 실제 비밀값으로 바꿔 클라이언트의 개인 설정에만 저장합니다.

```json
{
  "mcpServers": {
    "confluence": { "type": "http", "url": "https://MCP_HOST/confluence/mcp", "headers": { "Authorization": "Bearer YOUR_GATEWAY_KEY" } },
    "gitlab": { "type": "http", "url": "https://MCP_HOST/gitlab/mcp", "headers": { "Authorization": "Bearer YOUR_GATEWAY_KEY", "X-GitLab-Token": "YOUR_GITLAB_TOKEN" } },
    "kubernetes": { "type": "http", "url": "https://MCP_HOST/kubernetes/mcp", "headers": { "Authorization": "Bearer YOUR_GATEWAY_KEY" } },
    "harbor": { "type": "http", "url": "https://MCP_HOST/harbor/mcp", "headers": { "Authorization": "Bearer YOUR_GATEWAY_KEY" } },
    "xwiki": { "type": "http", "url": "https://MCP_HOST/xwiki/mcp", "headers": { "Authorization": "Bearer YOUR_GATEWAY_KEY" } }
  }
}
```

## 운영 점검

```powershell
curl.exe http://SERVER_IP:30080/livez
curl.exe http://SERVER_IP:30080/readyz
kubectl get pods,svc -n remote-mcp
kubectl logs -n remote-mcp deployment/mcp-access-gateway
```

Gateway는 연결 풀, 장시간 MCP 스트림, 요청 본문 크기 제한, 백엔드별 동시 요청 제한과 대기 시간 제한, 도구 호출 감사 로그를 지원합니다. 모든 Deployment는 2개 replica와 PodDisruptionBudget으로 구성되며, ClientIP 세션 고정으로 장시간 MCP 세션이 가능한 한 같은 Gateway와 백엔드 Pod를 사용합니다. Pod 장애 시 클라이언트가 MCP 세션을 다시 초기화해야 할 수 있습니다.

Gateway 기본 본문 한도는 1 MiB, 백엔드별 동시 요청은 8개입니다. 큰 파일 도구를 위해 한도를 올릴 때는 메모리 한도와 동시 요청 수도 함께 조정합니다.

Confluence만 배포할 때는 Gateway에 `MCP_ENABLED_BACKENDS=confluence`를 설정하면 해당 경로만 열리고 준비 상태도 해당 백엔드만 검사합니다. 생략하면 기존 다섯 백엔드를 유지합니다.
