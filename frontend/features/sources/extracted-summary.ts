const NON_COMPANY_HEADING_TOKENS = new Set([
  "대졸",
  "고졸",
  "전문대졸",
  "학사",
  "석사",
  "박사",
  "일반직",
  "정규직",
  "계약직",
  "기간제",
  "무기계약직",
  "전문계약직",
  "위촉직",
  "체험형",
  "채용형",
  "전환형",
  "신규",
  "수시",
  "공개",
  "정기",
  "장애인",
  "보훈",
  "지역인재",
  "청년",
  "글로벌",
  "상반기",
  "하반기",
  "신입",
  "경력",
  "인턴",
  "직원",
  "당사",
  "본사",
  "저희",
  "우리",
  "회사",
  "기관",
  "공단",
  "홈페이지",
  "채용홈페이지",
  "온라인",
]);

const INVALID_COMPANY_PREFIX =
  /^(?:\(기준\)|기준|구분|예정|채용|모집|선발|분야|직무|직렬|인원|내용|비고|마감|접수|지원|https?:|없음|해당)/i;
const INVALID_COMPANY_MARKER =
  /(?:경우|합니다|바랍니다|드립니다|입니다|언급|기재|작성|예정분야|주요업무|직무내용|○)/;
const CORPORATE_TITLE_SUFFIX = /(?:원장|사장|이사장|대표이사|청장|시장|군수|구청장)$/;

export function normalizeCompanySpacing(value: string) {
  return value
    .trim()
    .replace(/\s+/g, " ")
    .replace(/\s+(\(주\)|㈜)/g, "$1");
}

export function isValidCompanyName(value: string) {
  const cleaned = normalizeCompanySpacing(value);
  if (!cleaned || cleaned.length > 40 || cleaned.split(" ").length > 5) {
    return false;
  }
  const core = cleaned.replace(/\(주\)|㈜|주식회사|\s+/g, "").toLowerCase();
  if (
    NON_COMPANY_HEADING_TOKENS.has(cleaned.toLowerCase()) ||
    NON_COMPANY_HEADING_TOKENS.has(core)
  ) {
    return false;
  }
  if (
    INVALID_COMPANY_PREFIX.test(cleaned) ||
    INVALID_COMPANY_MARKER.test(cleaned)
  ) {
    return false;
  }
  return !CORPORATE_TITLE_SUFFIX.test(cleaned);
}

function recruitmentHeadingCompany(line: string) {
  const heading = line.replace(
    /^(?:20\d{2}(?:\s*년(?:도)?)?\s*)?(?:[상하]반기\s*)?/,
    "",
  );
  const candidate = heading.match(
    /^((?:[A-Z]{2,8}\s*)?[\p{L}][\p{L}\p{N}&.-]{1,29})\s+(?:신입(?:사원)?|경력(?:사원)?|인턴)\s+(?:공개\s*)?(?:채용|공채)(?:\s|$)/u,
  )?.[1];
  return candidate && isValidCompanyName(candidate) ? candidate : undefined;
}

export function extractedSummary(
  text: string,
  isPdf = false,
  candidateTitle?: string,
) {
  // Prefer the same-job HTML slot captured at extraction time. Body text can
  // contain unrelated company names from recommendations or advertising.
  const begin = "[URL 마감일 HTML 검토 데이터]";
  const end = "[URL 마감일 HTML 검토 끝]";
  let verifiedCompany: string | null | undefined;
  if (
    text.split(begin).length === 2 &&
    text.split(end).length === 2 &&
    text.trimEnd().endsWith(end)
  ) {
    const raw = text.split(begin)[1].split(end)[0].trim();
    if (raw.length <= 25000) {
      try {
        const data = JSON.parse(raw);
        if (
          data &&
          data.version === 1 &&
          typeof data.submitted_url === "string" &&
          typeof data.fetched_url === "string"
        ) {
          if (data.company_name === null) verifiedCompany = null;
          else if (
            typeof data.company_name === "string" &&
            data.company_name.trim().length > 0 &&
            data.company_name.length <= 200 &&
            !/[<>\u0000-\u001f]/.test(data.company_name)
          ) {
            verifiedCompany = data.company_name.trim();
          }
        }
      } catch {
        /* Historical plain-text extracts keep their labelled fallback. */
      }
    }
  }
  const lines = text
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  const openingLines = isPdf ? lines.slice(0, 8) : [];
  const titleIndex = openingLines.findIndex((line) =>
    /^(?:\[[^\]]{1,20}\]\s*)?20\d{2}(?:\s*년(?:도)?)?\s+.{0,150}(?:채용|모집|공모|공채)(?:\s|$)/.test(
      line,
    ),
  );
  const subtitle = openingLines[titleIndex + 1];
  const title =
    titleIndex < 0
      ? undefined
      : openingLines[titleIndex] +
        (subtitle && /^\([^)]{1,100}\)\s*공고$/.test(subtitle)
          ? ` ${subtitle}`
          : "");
  // PDFs often print the employer inside the recruitment heading.
  const pdfHeadingCompanies = openingLines.flatMap((line) => {
    const employer =
      line.match(
        /^([\p{L}][\p{L}\p{N}&.-]{1,39})\s+공고\s*제\s*20\d{2}\s*[-–—]/u,
      )?.[1] ||
      recruitmentHeadingCompany(line) ||
      line.match(
        /^([\p{L}][\p{L}\p{N}&.-]{1,29})(?:은|는)\s+[^.!?]{2,80}\s+자회사로서(?:\s|$)/u,
      )?.[1];
    return employer ? [employer] : [];
  });
  const companies: string[] = [];
  const deadlines: string[] = [];
  const corporateNames: string[] = [];
  const companyLabel =
    /^(?:회사명|기업명|업체명|채용 회사)(?:\s*[:：]\s*(.*)|\s+(.+))?$/;
  const deadlineLabel =
    /^(?:마감(?:일|\s*일시|\s*시간)|접수\s*(?:마감(?:일|\s*일시)?|종료(?:일)?|기한)|지원\s*마감(?:일)?|제출\s*기한|validThrough)(?:\s*(?:\(validThrough\)|원문))?(?:\s*[:：]\s*(.*)|\s+(.+))?$/i;
  const dateValue =
    /(?:\d{4}\s*(?:[.\-/]|년)\s*\d{1,2}|\d{1,2}\s*(?:[.\-/]|월)\s*\d{1,2}|채용\s*시\s*마감|상시\s*(?:채용|모집)|미정)/;
  for (let index = 0; index < lines.length; index++) {
    const line = lines[index];
    const company = line.match(companyLabel);
    if (company) {
      const value = company[1] || company[2] || lines[index + 1];
      if (
        value &&
        value.length <= 80 &&
        !deadlineLabel.test(value) &&
        !/^https?:/i.test(value)
      )
        companies.push(value);
    }
    // Standalone legal company names are a fallback, never the user-set title
    // or an arbitrary first line. Conflicting names remain unconfirmed.
    if (
      line.length <= 80 &&
      /^(?:(?:\(주\)|㈜|주식회사)\s*\S+|\S+\s*(?:\(주\)|㈜))$/.test(line) &&
      !/(?:모집|공고|마감|https?:|[<>])/.test(line)
    )
      corporateNames.push(line);
    // The generated ISO line is a service normalization, not a second printed
    // closing date. Keep the explicitly labelled original value in the summary.
    const deadline = line.startsWith("마감일 (정규화):")
      ? null
      : line.match(deadlineLabel);
    if (deadline) {
      const value = deadline[1] || deadline[2] || lines[index + 1];
      if (value && value.length <= 120 && dateValue.test(value))
        deadlines.push(value);
    }
  }
  const pdfInlineCompanies: string[] = [];
  if (
    isPdf &&
    companies.length === 0 &&
    corporateNames.length === 0 &&
    pdfHeadingCompanies.length === 0
  ) {
    const inlineCorp =
      /(?:^|[^가-힣A-Za-z0-9])((?:\(주\)|㈜|주식회사)\s*[가-힣A-Za-z0-9&·.-]{2,30})|([가-힣A-Za-z0-9&·.-]{2,30}(?:\(주\)|㈜|\s+(?:\(주\)|㈜)(?![가-힣A-Za-z0-9])|\s*주식회사))/g;
    for (const line of lines.slice(0, 20)) {
      for (const match of line.matchAll(inlineCorp)) {
        const raw = match[1] || match[2];
        if (!raw) continue;
        const candidate = normalizeCompanySpacing(raw);
        if (
          !/(?:모집|공고|마감|지원|채용|합격|접수|결격|기준|회사명)/.test(
            candidate,
          ) &&
          isValidCompanyName(candidate)
        ) {
          pdfInlineCompanies.push(candidate);
        }
      }
    }
    const introMatch = lines
      .slice(0, 20)
      .join(" ")
      .match(
        /(?:^|[^가-힣A-Za-z0-9])([가-힣A-Za-z0-9&·-]{2,25}(?:\s*(?:\(주\)|㈜))?)에서\s+(?:다음과\s+같이|아래와\s+같이|근무할\s+직원을|.{0,45}(?:인재를\s+모십니다|(?:신입|경력|신규)?(?:직원|사원|인턴)을?\s+(?:모집|채용)))/,
      );
    if (introMatch?.[1]) {
      const candidate = normalizeCompanySpacing(introMatch[1]);
      if (isValidCompanyName(candidate)) {
        pdfInlineCompanies.push(candidate);
      }
    }
  }
  const uniqueCompanies = [
    ...new Map(
      (companies.length
        ? companies
        : corporateNames.length
          ? corporateNames
          : pdfHeadingCompanies.length
            ? pdfHeadingCompanies
            : pdfInlineCompanies
      ).map((value) => [value.replace(/\(주\)|㈜|주식회사|\s/g, ""), value]),
    ).values(),
  ];
  const uniqueDeadlines = [
    ...new Map(
      deadlines.map((value) => [
        value
          .replace(/[.\/]/g, "-")
          .replace(/T(?=\d)/, " ")
          .replace(/\s+/g, " "),
        value,
      ]),
    ).values(),
  ];
  const candidateCompany =
    isPdf &&
    candidateTitle &&
    verifiedCompany === undefined &&
    !uniqueCompanies.length
      ? recruitmentHeadingCompany(candidateTitle)
      : undefined;
  return {
    title,
    company:
      verifiedCompany !== undefined
        ? verifiedCompany || "자료 내용에서 회사명을 확인하지 못했어요."
        : uniqueCompanies.length === 1
          ? uniqueCompanies[0]
          : uniqueCompanies.length
            ? "여러 회사명이 있어 자료 내용 확인이 필요해요."
            : candidateCompany || "자료 내용에서 회사명을 확인하지 못했어요.",
    companyFromCandidate: Boolean(candidateCompany),
    deadline:
      uniqueDeadlines.length === 1
        ? uniqueDeadlines[0]
        : uniqueDeadlines.length
          ? "여러 마감일이 있어 자료 내용 확인이 필요해요."
          : "자료 내용에서 마감일을 확인하지 못했어요.",
  };
}
