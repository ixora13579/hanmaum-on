"""권한관리 (1단계 빈 페이지)"""

from core.ui import guard, placeholder_page

guard("roles")

placeholder_page("권한관리", "관리자 권한 요청·부여·회수·만료를 관리합니다.")
