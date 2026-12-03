"""직원관리 (1단계 빈 페이지)"""

from core.ui import guard, placeholder_page

guard("employees")

placeholder_page("직원관리", "관리 범위 안의 직원 등록·수정·퇴직·비밀번호 초기화를 합니다.")
