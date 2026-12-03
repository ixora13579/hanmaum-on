"""안전 (1단계 빈 페이지)"""

from core.ui import guard, placeholder_page

guard("safety")

placeholder_page("안전보건", "기관별 체감온도·미세먼지·재해사례를 확인합니다.")
