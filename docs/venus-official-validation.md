# 비너스 공홈 크롤러 검증 — 2026-12-04

- ID: `venus_official`, Level 1 / URL 이미지 / 수동 색상 매핑.
- 공식 표본: https://www.venus-eshop.co.kr/product/VBR1823
- 입력: `VBR1823`, `VBR1823_GY`, `VBR1823_SK` (하이픈 색상 구분자도 허용).
- 공개 HTML의 `__PRELOADED_STATE__.__reactQuery.queries[].state.data`에서 상품 `id`, `master.masterId`, `type.master`를 대조한다. 추천·코디 상품은 수집하지 않는다.
- `variationAttributes.color`의 GY(그레이), SK(애플리콧)를 확인했다. 두 변형 상품 페이지의 갤러리가 동일하므로 배열·파일명·색감으로 사진 색상을 자동 추정하지 않는다.
- 실제 `variants.variationValues`의 둘레+컵 조합만 사용하며 품절 조합도 보존한다. 표본의 색상별 조합은 각각 20개이고 품절 `70C`도 포함한다.
- `variants.price`와 독립 `tieredPrices`의 `List Price Book`을 각각 확인한다. 표본은 컵에 따라 83,000/86,000/89,000원으로 달라 공통 판매가·정상가는 빈칸과 경고다. 최저가 대입이나 할인 역산은 없다.
- 공식 `imageGroups.large` 7개 컷을 사이트의 SFCC `disBaseLink` 변환 서비스(`sw=1200&q=90`)로 받는다. 원본 파일은 다수가 10MB를 넘는다. 원본 헤더의 픽셀 크기를 먼저 확인하고 500px 미만은 제외하며 원본보다 크게 요청하지 않는다. 바이트 해독, 정지 형식, 500px, 10MB, 비율 1.8, 글자·콜라주 보조 신호와 내용 해시를 검사한다. 의미 분류의 완전성을 보장하지 않으며 사진은 사용자가 색상 매핑 화면에서 최종 선택한다.
- 상세는 `imageGroups.detail` 원본 1장, 실제 공식 상품고시 표, `c_jitem=BR`에 연결된 공식 SizeGuide 1장이다. 공식 902.js의 상품종류별 가이드 연결만 사용한다. 리뷰·혜택·배송·카드사 배너는 요청하지 않는다.
- 카테고리 출력은 공식 `primaryCategoryId` 코드 `WMBRWI`다. 한국어 카테고리명을 추측하지 않는다.

## 검증 결과

- `tests/test_venus.py`: 11개 통과. 정확한 품번 식별, 브랜드명 없는 상품명, 색상 지정, 품절 사이즈, 독립 가격 및 누락, 선택 항목 생략, 이미지 검사·중복, 고시·가이드, SDK 출력 계약을 확인했다.
- 공식 실수집: 최초 약 31초 / 재검증 약 6초(CDN 캐시 영향), 사진 후보 7장, 2색상, 상세 이미지 2장, SDK 결과 XLSX 생성 성공.
- 매핑·내보내기 계약 검증: 테스트 선택으로 색상별 2행 및 추가이미지 5슬롯 생성 성공. 테스트 사진 배정은 실제 색상 인식의 검증 근거가 아니다.
- `tools/manage_brands.py check`: 등록 정보·코드 해시·문법 통과.
