# mcp-confluence

Confluence Data Center/Server REST API를 호출하는 C# 원격 MCP 서버입니다. Streamable HTTP와 legacy SSE를 지원합니다.

## 호환성

Confluence Cloud REST API v2가 아니라 Data Center/Server의 `/rest/api/...` REST v1 경로를 사용합니다. Confluence Server 5.5+, Data Center 5.6+, 8.5 LTS, 9.2 LTS/9.2.9, 최신 10.x Data Center까지 이어지는 REST 표면을 우선으로 잡았습니다.

- `/rest/api/user/current`
- `/rest/api/settings/systemInfo`
- `/rest/troubleshooting/1.0/pre-upgrade/info`
- `/rest/api/space`
- `/rest/api/content/search`
- `/rest/api/content/{id}`
- `/rest/api/content/{id}/child/page`
- `/rest/api/content`

## 빌드

```powershell
docker build -t local/mcp-confluence .
```

## 실행

```powershell
docker run --rm -p 127.0.0.1:42198:8080 `
  -e "CONFLUENCE_BASE_URL=https://confluence.example.local" `
  -e "CONFLUENCE_BEARER_TOKEN=<token>" `
  local/mcp-confluence
```

MCP 클라이언트는 Streamable HTTP `http://localhost:42198/mcp` 또는 legacy SSE `http://localhost:42198/sse`로 연결합니다.

## 도구

| 도구 | 설명 |
| --- | --- |
| `config` | Confluence URL, 인증 설정 상태, 호환성 정보를 반환합니다. |
| `server_info` | 대상 서버가 제공하는 경우 버전/서버 정보를 조회합니다. |
| `current_user` | 현재 Confluence 사용자를 조회합니다. |
| `list_spaces` | Space 목록을 조회합니다. |
| `get_space` | key로 Space 하나를 조회합니다. |
| `list_content` | `/rest/api/content` query parameter 방식으로 콘텐츠를 조회합니다. |
| `search_content` | CQL로 콘텐츠를 검색합니다. |
| `get_content` | ID로 콘텐츠를 조회합니다. |
| `list_child_pages` | 특정 콘텐츠 아래의 하위 페이지를 조회합니다. |
| `create_page` | storage 형식 본문으로 페이지를 생성합니다. |
| `update_page` | 다음 version 번호로 페이지를 갱신합니다. |
| `delete_content` | 콘텐츠를 삭제 또는 휴지통 처리합니다. |
| `update_page_auto` | version을 수동 관리하지 않고 페이지를 갱신합니다. 현재 version/space/title을 조회한 뒤 +1로 PUT하며, 409 발생 시 한 번 재시도합니다. |
| `append_to_page` | 페이지 끝에 storage 형식 조각을 이어붙입니다. 본문 전체를 재생성하지 않고 조각만 보내면 됩니다. |
| `prepend_to_page` | 페이지 앞에 storage 형식 조각을 붙입니다. 본문 전체를 재생성하지 않고 조각만 보내면 됩니다. |
| `replace_section` | 특정 heading 아래 섹션을 통째로 교체합니다. 다음 동급 이상 heading 직전까지가 섹션 범위이며, 여러 개 매칭되면 `occurrenceIndex`로 지정해야 합니다. |
| `append_to_section` | 섹션 끝(다음 경계 heading 직전)에 조각을 삽입합니다. |
| `insert_after_heading` | heading 바로 뒤에 조각을 삽입합니다. |
| `find_replace_text` | 본문에서 substring을 치환합니다. 커밋 전에 실제 매치 개수를 검증해 매크로 파라미터 내부 오탐을 방지합니다. |
| `get_section` | 페이지 전체를 받지 않고 heading으로 지정된 섹션만 읽어옵니다. |
| `preview_storage` | 커밋 전에 storage 조각의 XHTML well-formedness를 검증합니다. |

목록·검색 tool은 요청당 최대 100개를 기본 사용하며 `start`로 계속 조회할 수 있습니다.

## 환경변수

| 변수 | 기본값 | 용도 |
| --- | --- | --- |
| `CONFLUENCE_BASE_URL` | `http://confluence.local` | Confluence 기본 URL입니다. context path가 있으면 `https://host/confluence`처럼 포함합니다. |
| `CONFLUENCE_BEARER_TOKEN` | empty | Bearer token 인증입니다. |
| `CONFLUENCE_PAT` | empty | Bearer token 별칭입니다. Data Center personal access token을 넣기 좋습니다. |
| `CONFLUENCE_USERNAME` | empty | Basic 인증 사용자입니다. |
| `CONFLUENCE_API_TOKEN` | empty | Basic 인증 토큰 또는 비밀번호입니다. |
| `CONFLUENCE_PASSWORD` | empty | `CONFLUENCE_API_TOKEN`이 없을 때 쓰는 fallback secret입니다. |
| `CONFLUENCE_COOKIE` | empty | SSO/session proxy 환경용 원시 Cookie 헤더입니다. 예: `JSESSIONID=...` |
| `MCP_ENABLE_CONFLUENCE_WRITES` | `false` | `false`로 설정하면 create/update/delete 도구를 차단합니다. |


기본 실행은 읽기 전용입니다. 페이지 변경이 필요한 경우에만 `MCP_ENABLE_CONFLUENCE_WRITES=true`를 명시합니다. Confluence API 리다이렉트를 자동으로 따라가지 않으며 응답 쿠키도 재사용하지 않습니다.
