
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const THEME_KEY = "qstack-color-scheme";
  const LANG_KEY = "qstack-lang";
  let svgUid = 0;

  function nextId(prefix) {
    svgUid += 1;
    return `${prefix}-${svgUid}`;
  }

  function readJsonScript(id, fallback) {
    const node = document.getElementById(id);
    if (!node) return fallback;
    try {
      return JSON.parse(node.textContent || "");
    } catch (_err) {
      return fallback;
    }
  }

  let liveSnapshot = readJsonScript("qstack-dashboard-data", {});
  let snapshot = liveSnapshot;
  const runtime = readJsonScript("qstack-runtime-config", { mode: "static", token: null });

  function getSavedLang() {
    try {
      return localStorage.getItem(LANG_KEY) === "zh" ? "zh" : "en";
    } catch (_e) {
      return "en";
    }
  }

  /* ---- Full EN / ZH Internationalization Dictionary (default: English) ---- */
  const I18N = {
    en: {
      pageSuffix: "Project Progress",
      viewsLabel: "Views",
      navOverview: "Overview",
      navTimeline: "Timeline",
      navBoard: "Board",
      navSpecs: "Requirements",
      navWorkspace: "Workspace",
      navMetrics: "Metrics",
      headOverview: "Overview",
      headTimeline: "Timeline & Analytics",
      headBoard: "Board & Issues",
      headSpecs: "Requirements, ACs & Todos",
      headWorkspace: "Workspace",
      headMetrics: "Delivery Metrics",
      searchPlaceholder: "Search issues, specs... (⌘K)",
      searchClear: "Clear search",
      searchGroupIssues: "Issues ({n})",
      searchGroupSpecs: "Requirement Specs ({n})",
      searchGroupAdrs: "ADRs ({n})",
      searchGroupWorktrees: "Worktrees ({n})",
      searchEmpty: "No matching issues, specs, ADRs, or worktrees.",
      searchJumpBoard: "Board ({n}) →",
      searchJumpSpecs: "Specs ({n}) →",
      searchNavHint: "↑↓ navigate · Enter open · Esc close",
      refresh: "Refresh",
      syncing: "Syncing",
      exportHtml: "Export HTML",
      downloadJson: "Download JSON",
      samplePreview: "Sample Preview",
      exitSample: "Exit Sample Preview",
      lightTheme: "Light Theme",
      darkTheme: "Dark Theme",
      langLabel: "Language",
      langBadge: "EN / 中",
      liveLocal: "Live Local",
      samplePill: "Sample Preview",
      snapshotPrefix: "Snapshot",
      noticeOne: "1 Notice",
      noticeMany: "{n} Notices",
      branch: "Branch",
      window: "Window",
      updated: "Updated",
      dayProgress: "Day {d}/{t}",
      sampleBanner: "Previewing built-in sample project data (Gantt, burndown, funnel, workload, and heatmap). Repository files are untouched.",
      returnLive: "Return to Live Data",
      enableSample: "Enable Sample Preview",
      close: "Close",
      cancel: "Cancel",
      copy: "Copy",
      sweepTitle: "Sweep removable worktrees?",
      sweepBodyPrefix: "Only merged, clean, non-Desktop-App ",
      sweepBodyMid: " worktrees with zero non-regenerable leftovers will be removed (equivalent to ",
      sweepBodySuffix: "):",
      sweepConfirm: "Sweep Worktrees",
      noticesTitle: "Config & Data Notices ({n})",
      noticesSub: "Non-blocking notices — all other project data remains available.",
      noticesHealthy: "All configuration and data sources are healthy.",
      kpiOverall: "Overall Progress",
      kpiOpenDone: "Open / Done",
      kpiPrs: "Pull Requests",
      kpiSpecs: "Specs & Roadmap",
      kpiCode: "Code & Worktrees",
      kpiActiveTodo: "{a} active · {t} todo",
      kpiMergedDraft: "{m} merged · {d} draft",
      kpiSpecsRm: "{u} unfinished · {v} verify pending",
      kpiSpecsArchivedNote: "{s} active specs · {a} archived",
      kpiCommitsWt: "12w commits · {w} worktrees",
      burndownTitle: "Cycle Burndown",
      burnupTitle: "Cycle Burnup",
      burndownTab: "Burndown",
      burnupTab: "Burnup",
      bdSub: "{scope} · {tot} scope · {rem} remaining",
      bdLegendRem: "Remaining",
      bdLegendDone: "Completed",
      bdLegendIdeal: "Ideal guideline",
      bdLegendScope: "Total scope",
      today: "Today",
      bdEmpty: "No tracked issues in this repository yet. Connect GitHub Issues to plot burndown & burnup curves.",
      cycleHealth: "Cycle Health",
      dateTo: "{a} to {b}",
      ringComplete: "Complete",
      ringDelivery: "Delivery",
      ringCycle: "Cycle",
      ringRoadmap: "Roadmap",
      ringAc: "AC Checks",
      ringSpecs: "Specs",
      timeElapsed: "Time elapsed (Day {d}/{t})",
      funnelTitle: "Delivery Pipeline",
      funnelSub: "Conversion from planned scope to execution, review, and ship",
      openTimeline: "Open Timeline →",
      funnelEmpty: "No pipeline funnel data yet",
      heatmapTitle: "12-Week Activity Heatmap",
      heatmapSub: "Combined local git commits & qstack workflow events",
      heatmapEmpty: "No activity heatmap records yet",
      heatmapSummary: "{c} commits · {e} events (12w)",
      less: "Less",
      more: "More",
      weekdays: ["Mon", "", "Wed", "", "Fri", "", "Sun"],
      activeIssuesTitle: "Active & Upcoming Issues",
      activeIssuesSub: "Click any row to open the slide-over inspector",
      viewBoard: "View Board →",
      noOpenIssues: "No open GitHub issues right now.",
      recentCommitsTitle: "Recent Commits",
      noCommits: "No local commit history",
      ganttTitle: "Project Gantt Timeline",
      ganttSub: "{a} to {b} · Click any bar to inspect details",
      filterAll: "All",
      filterTasks: "Tasks",
      filterSpecs: "Specs",
      filterMilestones: "Milestones",
      ganttWorkItems: "Work Items ({n})",
      ganttEmpty: "No scheduled items match the current filter.",
      legendDone: "Done",
      legendInProgress: "In Progress",
      legendTodo: "Todo",
      legendSpec: "Spec",
      velocityTitle: "Weekly Velocity",
      velocitySub: "Last 8 ISO weeks — created vs completed tasks, merged PRs + commit trend",
      velocityEmpty: "No weekly velocity data yet",
      legendCreated: "Created",
      legendCompleted: "Completed",
      legendCommitsTrend: "Commits trend",
      legendPrsMerged: "Merged PRs",
      statusBreakdownTitle: "Status Breakdown",
      statusBreakdownSub: "Hover segments for exact counts and share",
      donutItems: "Items",
      donutEmpty: "No status distribution data yet",
      workloadTitle: "Team Workload",
      workloadSub: "Stacked done, in-progress, and todo tasks by assignee",
      workloadEmpty: "No assignee workload data yet",
      unassigned: "Unassigned",
      labelsAreasTitle: "Labels & Domain Areas",
      labelsAreasSub: "Completion rate by label or spec area",
      labelsAreasEmpty: "No labels or domain areas yet",
      boardAll: "All {n}",
      boardOpen: "Open {n}",
      boardVerify: "Verify {n}",
      boardDone: "Done {n}",
      allStatuses: "All statuses",
      allCycles: "All cycles",
      noCycle: "No cycle",
      currentSuffix: " (Current)",
      allAssignees: "All assignees",
      allLabels: "All labels",
      sortNum: "Sort: Number",
      sortProg: "Sort: Progress",
      sortUpd: "Sort: Updated",
      viewKanban: "Board",
      viewList: "List",
      emptyFilteredIssues: "No issues match the current filters.",
      emptyRepoIssues: "No GitHub issues found for this repository.",
      emptyCol: "Empty",
      tasksCap: "{n} issues ({o} open · {d} done) — click a row to inspect",
      colIssue: "Issue",
      colStatus: "Status",
      colProgress: "Progress",
      colCycle: "Cycle",
      colAcSub: "AC / Sub",
      colPrLocal: "PR / Local",
      colAssignee: "Assignee",
      roadmapTitle: "Milestone Roadmap",
      roadmapItems: "{c}/{t} items",
      specsTitle: "Requirements & Unfinished Work ({n})",
      specsNotCfg: "spec.large.requirementDir not configured",
      specsUnfinished: "Unfinished",
      specsVerifyPending: "Verify Pending",
      specsInProgress: "In Progress",
      specsPlanned: "Planned",
      specsOpen: "Open",
      specsDone: "Done",
      specsArchived: "Legacy / Archived",
      specsCap: "{n} matching items — click a row to inspect details & ACs",
      colSpec: "Requirement / Issue",
      colArea: "Area",
      colAcProg: "AC & Progress",
      colSizeDesign: "Links / Meta",
      specsEmpty: "No requirements match the current filters.",
      reqSubItems: "Unfinished & Specs",
      reqSubAcQueue: "AC & Verify Queue ({n})",
      reqSubTodos: "Todos & Roadmap ({n})",
      kpiUnfinishedTitle: "Unfinished",
      kpiUnfinishedSub: "{s} specs · {i} issues",
      kpiVerifyTitle: "Verify Pending",
      kpiVerifySub: "verify-later & post-ship checks",
      kpiPendingAcTitle: "Unchecked ACs",
      kpiPendingAcSub: "{i} issue · {l} local",
      kpiLocalTodosTitle: "Todos & Roadmap",
      kpiLocalTodosSub: "{t} local todos · {r} roadmap open",
      srcAll: "All sources",
      srcSpecs: "Spec Docs",
      srcIssues: "GitHub Issues",
      allAreas: "All areas",
      onlyUncheckedAc: "Has unchecked AC",
      sortUrgency: "Sort: Urgency",
      sortPendingAc: "Sort: Pending ACs",
      acLeft: "{n} left",
      acHeadingsCount: "{n} ACs (spec)",
      specAcHeadingsSec: "Defined Acceptance Criteria ({n})",
      pendingFollowupsSec: "Open Verification Follow-ups ({n})",
      acQueueAll: "All Pending",
      acQueueVerify: "Verify Pending",
      acQueueLocal: "Local Editable",
      acQueueGithub: "GitHub Issues",
      acQueueHeadings: "Spec AC Definitions",
      showChecked: "Show checked",
      acQueueEmpty: "No pending acceptance criteria match the current filter.",
      acEditableTag: "Local Markdown",
      acGithubTag: "GitHub Issue",
      acVerifEvidenced: "Verified evidence",
      acVerifDeclared: "Manual check (unverified)",
      todosTitle: "Local Project Todos ({o} open · {t} total)",
      todoPlaceholder: "Add a verification item, AC follow-up, or todo...",
      todoRefPlaceholder: "Ref (#4352 / REQ-673)",
      todoAddBtn: "Add Todo",
      todoCatVerify: "Verify",
      todoCatFollowup: "Follow-up",
      todoCatTodo: "Todo",
      todoOpenTab: "Open ({n})",
      todoDoneTab: "Done ({n})",
      todoAllTab: "All ({n})",
      todoEmpty: "No local todos yet. Add items above to track pending verifications and follow-ups.",
      todoStaticHint: "Run `qstack dashboard` locally to add/check local todos and toggle local Markdown ACs.",
      addLocalTodoBtn: "+ Local Todo",
      verifyPendingBtn: "Verify Pending ({n}) →",
      propDelivery: "Delivery",
      propPriority: "Priority",
      deleteBtn: "Delete",
      toastTodoAdded: "Added local todo",
      toastTodoUpdated: "Updated local todo",
      toastTodoDeleted: "Removed local todo",
      toastTodoFail: "Todo update failed: {e}",
      toastCbChecked: "Checked AC in {p}",
      toastCbUnchecked: "Unchecked AC in {p}",
      toastCbFail: "Checkbox update failed: {e}",
      wfTitle: "Wayfinder Frontier",
      wfDecided: "Decided",
      wfFog: "Fog of War",
      wfOos: "Out of Scope",
      wfNodes: "Nodes",
      wfEmpty: "No active wayfinder:map issues.",
      adrTitle: "Architecture Decisions ({n})",
      adrEmpty: "docs.adrDir not configured.",
      wtTitle: "Linked Worktrees ({n})",
      wtSub: "Protects Claude Desktop (.claude/worktrees/*) and unmerged branches",
      sweepBtn: "Sweep Removable ({n})",
      copySweepCli: "Copy Sweep CLI",
      wtCap: "Local linked git worktrees",
      colBranchPath: "Branch / Path",
      colMerged: "Merged",
      colDirtyAhead: "Dirty / Ahead",
      colNotes: "Notes",
      safeToRemove: "Safe to remove",
      wtEmpty: "No linked worktrees outside main checkout.",
      apTitle: "Autopilot Runs & Decision Trails ({n})",
      apIterations: "Iterations",
      apBudget: "Time Budget",
      apInspectTrail: "Inspect decisions.tsv ({n} rows)",
      colTime: "Time",
      colPhase: "Phase",
      colDecision: "Decision",
      colEvidence: "Evidence",
      colResult: "Result",
      apEmptyPre: "No autopilot runs recorded yet (start with ",
      apEmptyPost: ").",
      evTitle: "Verification Evidence Ledger ({n})",
      evVerified: "HEAD {s} verified",
      evMissing: "HEAD {s} missing evidence",
      evCap: "SHA-bound verification records (with patch-id carry-over across clean rebases)",
      colCommit: "Commit",
      colKind: "Kind",
      colSummary: "Summary",
      evEmptyPre: "No evidence entries recorded yet (use ",
      evEmptyPost: ").",
      standaloneTrailsTitle: "Standalone Decision Trails ({n})",
      eventsTitle: "Events ({d}d)",
      doneStarted: "Done / Started",
      boardSyncs: "{n} board syncs",
      mergeWatch: "Merge Watch",
      heldFailed: "{h} held · {f} failed",
      apDone: "Autopilot Done",
      ticksBreakers: "{t} ticks · {b} breakers",
      noTrials: "No trials",
      dailyTitle: "Daily Workflow Activity (14d)",
      dailySub: "Stacked by merged, held, and other workflow events",
      dailyLegendMerged: "Merged",
      dailyLegendHeld: "Held",
      dailyLegendOther: "Other activity",
      dailyEmpty: "No recent workflow events",
      mwHoldTitle: "Merge Watch & Hold Reasons",
      mwChecks: "Checks",
      noHolds: "No merge holds or gate failures in this window.",
      recentEvTitle: "Recent Workflow Events ({n})",
      recentEvCap: "Recent entries from local events.jsonl",
      colEvent: "Event",
      colPayload: "Payload",
      recentEvEmpty: "No workflow events logged in this window.",
      propStatus: "Status",
      propCycle: "Cycle",
      propAssignee: "Assignee",
      propProgress: "Progress",
      propTier: "Tier",
      propId: "ID",
      propLength: "Length",
      propFile: "File",
      linesUnit: "{n} / {m} lines",
      completion: "Completion",
      linkedPrs: "Linked Pull Requests",
      acSection: "Acceptance Criteria ({c}/{t})",
      latestNote: "Latest Status Note (@{a} · {t})",
      milestonesSec: "Milestones ({n})",
      localCtx: "Local Context",
      archived: "Archived",
      workDir: "Work Dir",
      quickCli: "Quick CLI Commands",
      openGithub: "Open on GitHub",
      openIssue: "Open Issue #{n}",
      linkedDesign: "Linked Design Doc",
      specAcSec: "Spec Acceptance Criteria ({c}/{t})",
      linked: "Linked",
      missing: "Missing",
      planned: "Planned",
      inProgress: "In Progress",
      completed: "Completed",
      toastSampleOn: "Sample preview enabled (live project untouched)",
      toastSampleOff: "Returned to live project data",
      toastThemeSys: "Theme set to match system",
      toastThemeDark: "Switched to Dark theme",
      toastThemeLight: "Switched to Light theme",
      toastLangZh: "已切换为中文界面",
      toastLangEn: "Switched to English",
      toastRefreshed: "Synced latest project progress",
      toastRefreshFail: "Refresh failed: {e}",
      toastExported: "Exported static HTML to {p}",
      toastDownloaded: "Downloaded project JSON snapshot",
      toastExportFail: "Export failed: {e}",
      toastSweepNone: "No REMOVABLE worktrees to clean",
      toastSweepOk: "Removed {r} worktree(s)",
      toastSweepPartial: "Sweep finished: {r} removed, {f} failed",
      toastSweepFail: "Sweep failed: {e}",
      toastCopied: "Copied {lbl}",
      toastCopyFail: "Copy failed — select and copy manually",
      boardFrontier: "Frontier {n}",
      boardBlocked: "Blocked {n}",
      boardNeedsHuman: "Human {n}",
      hideWayfinder: "Hide Wayfinder",
      allMilestones: "All milestones",
      viewHierarchy: "Hierarchy",
      viewEpics: "Epics",
      epicsTitle: "Epics",
      epicsOpenView: "All epics",
      epicsEmpty: "No issue has sub-issues yet.",
      epicsShowClosed: "Show closed ({n})",
      epicsCounts: "{d} done · {p} in progress · {t} to do",
      epicsBlocked: "{n} blocked",
      epicsHiddenChildren: "+{n} more not loaded",
      epicsSubIssues: "Sub-issues ({n})",
      reqSubTriageDrift: "Triage & Drift ({n})",
      reqSubDocs: "Wayfinder, Designs & ADRs ({n})",
      triageTitle: "Triage Intake Queue ({n} need attention)",
      triageSub: "Honors docs.triageLabels — oldest first for attention buckets",
      triageUnlabeled: "Unlabeled ({n})",
      triageNeedsTriage: "Needs Triage ({n})",
      triageInfoReplied: "Needs Info · Reporter Replied ({n})",
      triageInfoWaiting: "Needs Info · Waiting ({n})",
      triageReadyAgent: "Ready for Agent · AFK ({n})",
      triageReadyHuman: "Ready for Human ({n})",
      triageConflicts: "Conflicting State Labels ({n})",
      triageOutOfScope: "Out of Scope Archive ({n})",
      triageEmpty: "Triage inbox is clear — no issues waiting for triage.",
      triageBtnAgent: "→ Agent",
      triageBtnHuman: "→ Human",
      triageBtnVerify: "Toggle Verify",
      driftTitle: "Consistency Drift & Spec Hygiene ({n})",
      driftSub: "Automated cross-checks across specs, GitHub issues, board, PRs, and roadmap",
      driftEmpty: "No spec/issue/board/roadmap drift detected.",
      driftHigh: "HIGH",
      driftMedium: "MED",
      driftLow: "LOW",
      wfDecisionsList: "Decisions so far ({n})",
      wfFogList: "Not yet specified / Fog ({n})",
      wfTicketsTitle: "Decision Tickets ({n})",
      wfFrontierTag: "Frontier",
      wfClaimedTag: "Claimed",
      wfBlockedTag: "Blocked",
      designsTitle: "Design Documents ({n})",
      designsOrphan: "Unlinked",
      designsEmpty: "spec.large.designDir not configured or empty.",
      overLimitWarn: "Over limit ({n}/{m}L)",
      scratchTicketsTitle: "Local Scratch Tickets ({n})",
      propMilestone: "Milestone",
      propEstimate: "Estimate",
      propSchedule: "Schedule",
      propParent: "Parent",
      subIssuesSec: "Sub-Issues ({c}/{t})",
      blockedBySec: "Blocked By ({n})",
      blockingSec: "Blocking ({n})",
      acEvidenceSec: "AC Evidence & PR Traceability ({n})",
      bodyPreviewSec: "Issue Spec / Description",
      docPreviewSec: "Markdown Document Preview",
      loadingDoc: "Loading document...",
      loadDocBtn: "Load preview",
      refreshIssueBtn: "Sync #{n}",
      postNoteTitle: "Post Task Note / Milestone",
      notePlaceholder: "**Done:** ...\n**Next:** ...\n**Blockers:** none",
      noteMilestoneLabel: "Append as permanent Milestone comment",
      postNoteBtn: "Post Note",
      noteErrorEmpty: "Please enter a non-empty task note before posting.",
      boardControlTitle: "GitHub Board & Labels",
      githubWriteDisabledHint: "Read-only GitHub mode. Set `dashboard.allowGitHubWrites: true` in `.claude/qstack.json` to enable direct GitHub actions.",
      githubCheckboxEditableTag: "GitHub (Editable)",
      createIssueBtn: "+ New Issue",
      createIssueTitle: "Create GitHub Issue",
      issueTitleLabel: "Title",
      issueTitlePlaceholder: "Concise issue title",
      issueTitleError: "Please enter an issue title.",
      issueBodyLabel: "Description / Acceptance Criteria",
      issueBodyPlaceholder: "## What to build\n...\n\n## Acceptance Criteria\n- [ ] ...",
      issueLabelsLabel: "Labels (comma-separated)",
      issueLabelsPlaceholder: "enhancement, ready-for-agent",
      promoteToIssueBtn: "→ Issue",
      editBtn: "Edit",
      saveBtn: "Save",
      inspectIssueBtn: "Inspect #{n}",
      inspectSpecBtn: "Inspect {id}",
      prConflictBadge: "CONFLICT",
      dateSourceScheduled: "Scheduled ({s})",
      dateSourceEstimated: "Estimated",
      toastIssueSynced: "Synced #{n}",
      toastGhCbUpdated: "Updated AC checkbox on #{n}",
      toastBoardUpdated: "Updated board fields for #{n}",
      toastNotePosted: "Posted task note on #{n}",
      toastLabelsUpdated: "Updated labels on #{n}",
      toastIssueCreated: "Created GitHub Issue #{n}",
      toastGhActionFail: "GitHub action failed: {e}",
      progSources: {
        closed: "Closed",
        "sub-issues+ac": "Sub-issues + ACs",
        "sub-issues": "Sub-issues",
        ac: "AC checklist",
        "pr-merged": "PR merged",
        "pr-open": "PR in review",
        "pr-draft": "Draft PR",
        "in-progress": "In progress",
        todo: "Not started",
      },
    },
    zh: {
      pageSuffix: "项目管理进度",
      viewsLabel: "工作视图",
      navOverview: "总览",
      navTimeline: "排期甘特",
      navBoard: "任务看板",
      navSpecs: "需求与验收",
      navWorkspace: "本地工作区",
      navMetrics: "交付统计",
      headOverview: "项目总览",
      headTimeline: "排期甘特与分析",
      headBoard: "任务与看板",
      headSpecs: "需求、验收 AC 与待办",
      headWorkspace: "本地工作区",
      headMetrics: "交付统计",
      searchPlaceholder: "搜索任务 / 需求 (⌘K)",
      searchClear: "清空搜索",
      searchGroupIssues: "任务 Issues ({n})",
      searchGroupSpecs: "需求文档 Specs ({n})",
      searchGroupAdrs: "架构决策 ADRs ({n})",
      searchGroupWorktrees: "本地 Worktrees ({n})",
      searchEmpty: "未找到匹配的任务、需求、ADR 或 Worktree。",
      searchJumpBoard: "看板查看 ({n}) →",
      searchJumpSpecs: "需求查看 ({n}) →",
      searchNavHint: "↑↓ 选择 · Enter 打开 · Esc 关闭",
      refresh: "刷新",
      syncing: "同步中",
      exportHtml: "导出静态页",
      downloadJson: "下载 JSON",
      samplePreview: "示例数据预览",
      exitSample: "退出示例预览",
      lightTheme: "浅色外观",
      darkTheme: "深色外观",
      langLabel: "语言",
      langBadge: "中 / EN",
      liveLocal: "实时本地",
      samplePill: "示例预览",
      snapshotPrefix: "静态快照",
      noticeOne: "1 条提示",
      noticeMany: "{n} 条提示",
      branch: "当前分支",
      window: "周期时间",
      updated: "同步时间",
      dayProgress: "第 {d}/{t} 天",
      sampleBanner: "当前正在预览内置的完整项目示例数据（用于体验甘特排期、燃尽/燃起、漏斗、负载与热力图），不会改动仓库任何文件。",
      returnLive: "返回真实项目数据",
      enableSample: "开启示例数据预览",
      close: "关闭",
      cancel: "取消",
      copy: "复制",
      sweepTitle: "确认清理可移除 Worktree？",
      sweepBodyPrefix: "仅移除已合并、工作区干净、无非再生遗留且非 Desktop App 管理的 ",
      sweepBodyMid: " worktree（等价于 ",
      sweepBodySuffix: "）：",
      sweepConfirm: "确认清理",
      noticesTitle: "配置与数据提示 ({n})",
      noticesSub: "非阻断提示：不影响看板其余数据的正常展示。",
      noticesHealthy: "当前配置与数据源一切正常。",
      kpiOverall: "总完成度",
      kpiOpenDone: "未完成 / 已完成",
      kpiPrs: "Pull Requests",
      kpiSpecs: "需求与规划",
      kpiCode: "代码与工作区",
      kpiActiveTodo: "进行中 {a} · 待开始 {t}",
      kpiMergedDraft: "已合并 {m} · Draft {d}",
      kpiSpecsRm: "未完成 {u} · 待验收 {v}",
      kpiSpecsArchivedNote: "活跃需求 {s} · 归档 {a}",
      kpiCommitsWt: "12 周提交 · Worktree {w}",
      burndownTitle: "周期燃尽曲线",
      burnupTitle: "周期燃起曲线",
      burndownTab: "燃尽",
      burnupTab: "燃起",
      bdSub: "{scope} · 总范围 {tot} · 剩余 {rem}",
      bdLegendRem: "实际剩余",
      bdLegendDone: "累计完成",
      bdLegendIdeal: "理想基线",
      bdLegendScope: "范围总量",
      today: "今日",
      bdEmpty: "当前仓库暂无已追踪的任务记录（连接 GitHub Issues 后自动绘制燃尽/燃起曲线）。",
      cycleHealth: "周期健康与多维进度",
      dateTo: "{a} 至 {b}",
      ringComplete: "总完成度",
      ringDelivery: "总体交付",
      ringCycle: "当前周期",
      ringRoadmap: "Roadmap",
      ringAc: "AC 验收",
      ringSpecs: "需求文档",
      timeElapsed: "周期时间已过 (第 {d}/{t} 天)",
      funnelTitle: "研发交付漏斗",
      funnelSub: "从需求池到执行、评审直至交付的阶段转化",
      openTimeline: "查看排期甘特 →",
      funnelEmpty: "暂无交付漏斗数据",
      heatmapTitle: "12 周研发活跃热力图",
      heatmapSub: "聚合本地 Git 提交与 qstack 工作流事件",
      heatmapEmpty: "暂无活跃热力图记录",
      heatmapSummary: "近 12 周 {c} 次提交 · {e} 次事件",
      less: "少",
      more: "多",
      weekdays: ["一", "", "三", "", "五", "", "日"],
      activeIssuesTitle: "进行中与待推进任务",
      activeIssuesSub: "点击任意条目在右侧展开详情抽屉",
      viewBoard: "全部任务 →",
      noOpenIssues: "当前没有未完成的 GitHub Issues。",
      recentCommitsTitle: "近期代码提交",
      noCommits: "暂无本地提交历史",
      ganttTitle: "项目甘特排期图",
      ganttSub: "{a} 至 {b} · 点击进度条查看右侧详情抽屉",
      filterAll: "全部",
      filterTasks: "任务",
      filterSpecs: "需求",
      filterMilestones: "里程碑",
      ganttWorkItems: "工作项 ({n})",
      ganttEmpty: "当前筛选条件下暂无排期项。",
      legendDone: "已完成",
      legendInProgress: "进行中",
      legendTodo: "待开始",
      legendSpec: "需求规格",
      velocityTitle: "周交付速度与提交趋势",
      velocitySub: "近 8 周新增任务 vs 完成交付、合并 PR + 提交曲线",
      velocityEmpty: "暂无周交付速度数据",
      legendCreated: "新增任务",
      legendCompleted: "完成任务",
      legendCommitsTrend: "提交趋势",
      legendPrsMerged: "合并 PR",
      statusBreakdownTitle: "任务状态分布环",
      statusBreakdownSub: "悬停查看各状态数量与占比",
      donutItems: "总工作项",
      donutEmpty: "暂无状态分布数据",
      workloadTitle: "团队成员工作负载",
      workloadSub: "按负责人统计已完成 / 进行中 / 待开始",
      workloadEmpty: "暂无负责人负载数据",
      unassigned: "未分配",
      labelsAreasTitle: "模块领域与标签进度",
      labelsAreasSub: "按功能域或标签统计完成率",
      labelsAreasEmpty: "暂无模块领域或标签统计",
      boardAll: "全部 {n}",
      boardOpen: "未完成 {n}",
      boardVerify: "待验收 {n}",
      boardDone: "已完成 {n}",
      allStatuses: "全部状态",
      allCycles: "全部周期",
      noCycle: "未分配周期",
      currentSuffix: " (当前)",
      allAssignees: "全部负责人",
      allLabels: "全部标签",
      sortNum: "按编号",
      sortProg: "按进度",
      sortUpd: "按最近更新",
      viewKanban: "看板",
      viewList: "列表",
      emptyFilteredIssues: "当前筛选条件下没有匹配的任务。",
      emptyRepoIssues: "当前仓库尚无 GitHub Issues。",
      emptyCol: "空",
      tasksCap: "匹配 {n} 个任务（未完成 {o} · 已完成 {d}），点击打开右侧详情",
      colIssue: "任务",
      colStatus: "状态",
      colProgress: "进度",
      colCycle: "周期",
      colAcSub: "AC / 子任务",
      colPrLocal: "PR / 本地",
      colAssignee: "负责人",
      roadmapTitle: "里程碑路线图",
      roadmapItems: "{c}/{t} 项",
      specsTitle: "需求与未完成事项 ({n})",
      specsNotCfg: "未配置 spec.large.requirementDir",
      specsUnfinished: "未完成",
      specsVerifyPending: "待验收",
      specsInProgress: "进行中",
      specsPlanned: "计划中",
      specsOpen: "未完成",
      specsDone: "已完成",
      specsArchived: "历史归档",
      specsCap: "匹配 {n} 条记录 · 点击查看详情与 AC",
      colSpec: "需求 / Issue",
      colArea: "领域",
      colAcProg: "AC 与进度",
      colSizeDesign: "关联 / 状态",
      specsEmpty: "当前筛选条件下没有匹配的需求。",
      reqSubItems: "未完成需求清单",
      reqSubAcQueue: "待验收 AC 清单 ({n})",
      reqSubTodos: "待办与路线图 ({n})",
      kpiUnfinishedTitle: "未完成需求",
      kpiUnfinishedSub: "需求文档 {s} · Issue {i}",
      kpiVerifyTitle: "待验收项",
      kpiVerifySub: "verify-later 与上线后待验收",
      kpiPendingAcTitle: "待勾 AC 项",
      kpiPendingAcSub: "Issue {i} · 本地 {l}",
      kpiLocalTodosTitle: "本地待办与路线图",
      kpiLocalTodosSub: "待办 {t} · 路线图未完成 {r}",
      srcAll: "全部来源",
      srcSpecs: "需求文档",
      srcIssues: "GitHub Issues",
      allAreas: "全部领域",
      onlyUncheckedAc: "仅含未勾 AC",
      sortUrgency: "按紧急度",
      sortPendingAc: "按未勾 AC 数",
      acLeft: "剩 {n} 项",
      acHeadingsCount: "{n} 条 AC（文档定义）",
      specAcHeadingsSec: "文档定义的验收标准 ({n})",
      pendingFollowupsSec: "关联待验收跟进单 ({n})",
      acQueueAll: "全部待验收",
      acQueueVerify: "待验收优先",
      acQueueLocal: "本地可勾选",
      acQueueGithub: "GitHub Issues",
      acQueueHeadings: "文档 AC 定义",
      showChecked: "显示已勾选",
      acQueueEmpty: "当前筛选下暂无待验收 AC 项。",
      acEditableTag: "本地 Markdown",
      acGithubTag: "GitHub Issue",
      acVerifEvidenced: "有验证证据",
      acVerifDeclared: "人工声明（无自动证据）",
      todosTitle: "项目本地待办（未完成 {o} / 总计 {t}）",
      todoPlaceholder: "添加一条待验收事项、AC 跟进或待办...",
      todoRefPlaceholder: "关联 (#4352 / REQ-673)",
      todoAddBtn: "添加待办",
      todoCatVerify: "待验收",
      todoCatFollowup: "跟进",
      todoCatTodo: "待办",
      todoOpenTab: "未完成 ({n})",
      todoDoneTab: "已完成 ({n})",
      todoAllTab: "全部 ({n})",
      todoEmpty: "暂无本地待办。可在上方快速记录需要人工验收或跟进的事项。",
      todoStaticHint: "实时本地模式（`qstack dashboard`）下可直接增删本地待办并勾选本地 Markdown 里的 AC 框。",
      addLocalTodoBtn: "+ 记为本地待办",
      verifyPendingBtn: "待验收 ({n}) →",
      propDelivery: "交付状态",
      propPriority: "优先级",
      deleteBtn: "删除",
      toastTodoAdded: "已添加本地待办",
      toastTodoUpdated: "已更新本地待办",
      toastTodoDeleted: "已删除本地待办",
      toastTodoFail: "待办更新失败: {e}",
      toastCbChecked: "已勾选 {p} 中的 AC",
      toastCbUnchecked: "已取消勾选 {p} 中的 AC",
      toastCbFail: "勾选更新失败: {e}",
      wfTitle: "Wayfinder 探索前沿",
      wfDecided: "已决策",
      wfFog: "探索迷雾",
      wfOos: "范围外",
      wfNodes: "决策节点",
      wfEmpty: "当前无 wayfinder:map 探索地图。",
      adrTitle: "架构决策 ADRs ({n})",
      adrEmpty: "未配置 docs.adrDir。",
      wtTitle: "关联 Worktrees ({n})",
      wtSub: "自动保护 Claude Desktop (.claude/worktrees/*) 与未合并分支",
      sweepBtn: "清理可移除 ({n})",
      copySweepCli: "复制清理命令",
      wtCap: "本地关联 Git Worktree 状态列表",
      colBranchPath: "分支 / 路径",
      colMerged: "已合并",
      colDirtyAhead: "脏文件 / Ahead",
      colNotes: "说明",
      safeToRemove: "可安全移除",
      wtEmpty: "当前主仓库外没有活跃的 linked worktree。",
      apTitle: "Autopilot 运行与决策轨迹 ({n})",
      apIterations: "迭代进度",
      apBudget: "时间预算",
      apInspectTrail: "展开 decisions.tsv ({n} 行)",
      colTime: "时间",
      colPhase: "阶段",
      colDecision: "决策",
      colEvidence: "证据",
      colResult: "结果",
      apEmptyPre: "尚无 Autopilot 运行记录（使用 ",
      apEmptyPost: " 启动）。",
      evTitle: "SHA 验证证据账本 ({n})",
      evVerified: "HEAD {s} 通过",
      evMissing: "HEAD {s} 缺失证据",
      evCap: "SHA 绑定验证记录（支持 clean rebase patch-id 延续）",
      colCommit: "Commit",
      colKind: "类型",
      colSummary: "摘要",
      evEmptyPre: "尚无验证证据记录（使用 ",
      evEmptyPost: " 记录）。",
      standaloneTrailsTitle: "独立决策轨迹 ({n})",
      eventsTitle: "事件总数 ({d}天)",
      doneStarted: "任务完成 / 启动",
      boardSyncs: "Board Sync {n}",
      mergeWatch: "Merge Watch",
      heldFailed: "Held {h} · Failed {f}",
      apDone: "Autopilot 完成",
      ticksBreakers: "Ticks {t} · Breakers {b}",
      noTrials: "无记录",
      dailyTitle: "每日工作流活跃（近 14 天）",
      dailySub: "按已合并、Hold 阻断与常规工作流事件堆叠展示",
      dailyLegendMerged: "已合并",
      dailyLegendHeld: "Hold 阻断",
      dailyLegendOther: "其他事件",
      dailyEmpty: "暂无近期工作流事件",
      mwHoldTitle: "Merge Watch 与 Hold 原因",
      mwChecks: "Merge 检测",
      noHolds: "统计窗口内无 Merge Hold 或阻断记录。",
      recentEvTitle: "最近工作流事件 ({n})",
      recentEvCap: "来自本地 events.jsonl",
      colEvent: "事件",
      colPayload: "数据",
      recentEvEmpty: "统计窗口内无事件日志记录。",
      propStatus: "状态",
      propCycle: "周期",
      propAssignee: "负责人",
      propProgress: "进度依据",
      propTier: "规格层级",
      propId: "标识",
      propLength: "篇幅",
      propFile: "路径",
      linesUnit: "{n} / {m} 行",
      completion: "完成进度",
      linkedPrs: "关联 Pull Requests",
      acSection: "验收标准 AC ({c}/{t})",
      latestNote: "最新进度说明 (@{a} · {t})",
      milestonesSec: "里程碑记录 ({n})",
      localCtx: "本地关联上下文",
      archived: "已归档",
      workDir: "工作目录",
      quickCli: "快捷 CLI 命令",
      openGithub: "在 GitHub 中打开",
      openIssue: "打开 Issue #{n}",
      linkedDesign: "关联设计文档",
      specAcSec: "文档内 AC 检查项 ({c}/{t})",
      linked: "已关联",
      missing: "缺失",
      planned: "规划中",
      inProgress: "进行中",
      completed: "已完成",
      toastSampleOn: "已切换为示例预览数据（不影响真实项目）",
      toastSampleOff: "已恢复真实项目数据",
      toastThemeSys: "主题已恢复跟随系统",
      toastThemeDark: "已切换深色外观",
      toastThemeLight: "已切换浅色外观",
      toastLangZh: "已切换为中文界面",
      toastLangEn: "Switched to English",
      toastRefreshed: "已同步项目最新进度",
      toastRefreshFail: "刷新失败: {e}",
      toastExported: "已导出静态页到 {p}",
      toastDownloaded: "已下载项目 JSON 快照",
      toastExportFail: "导出失败: {e}",
      toastSweepNone: "当前没有可安全清理的 REMOVABLE worktree",
      toastSweepOk: "已安全清理 {r} 个 worktree",
      toastSweepPartial: "清理完成：移除 {r} 个，失败 {f} 个",
      toastSweepFail: "清理失败: {e}",
      toastCopied: "已复制{lbl}",
      toastCopyFail: "复制失败，请手动复制",
      boardFrontier: "可执行 Frontier {n}",
      boardBlocked: "被阻塞 {n}",
      boardNeedsHuman: "待人工 {n}",
      hideWayfinder: "隐藏 Wayfinder",
      allMilestones: "全部里程碑",
      viewHierarchy: "层级",
      viewEpics: "Epics",
      epicsTitle: "Epics",
      epicsOpenView: "全部 Epics",
      epicsEmpty: "还没有带子任务的 issue。",
      epicsShowClosed: "显示已关闭 ({n})",
      epicsCounts: "完成 {d} · 进行中 {p} · 待办 {t}",
      epicsBlocked: "阻塞 {n}",
      epicsHiddenChildren: "另有 {n} 个未加载",
      epicsSubIssues: "子任务 ({n})",
      reqSubTriageDrift: "分诊与漂移 ({n})",
      reqSubDocs: "探索、设计与 ADR ({n})",
      triageTitle: "Triage 分诊收件箱（{n} 项待处理）",
      triageSub: "遵循 docs.triageLabels 映射 · 待处理桶按最早创建排序",
      triageUnlabeled: "未打标签 ({n})",
      triageNeedsTriage: "待分诊 needs-triage ({n})",
      triageInfoReplied: "待补充 · 提出人已回复 ({n})",
      triageInfoWaiting: "待补充 · 等待回复 ({n})",
      triageReadyAgent: "可派发给 Agent · AFK ({n})",
      triageReadyHuman: "需人工处理 ({n})",
      triageConflicts: "状态标签冲突 ({n})",
      triageOutOfScope: "Out of Scope 归档 ({n})",
      triageEmpty: "分诊收件箱已清空，当前无待分诊 Issue。",
      triageBtnAgent: "→ 交给 Agent",
      triageBtnHuman: "→ 需人工",
      triageBtnVerify: "切换待验收",
      driftTitle: "一致性漂移与规格巡检 ({n})",
      driftSub: "自动交叉检查需求文档、GitHub Issue、看板、PR 与 Roadmap 之间的状态错位",
      driftEmpty: "未发现需求文档、Issue、看板或路线图状态漂移。",
      driftHigh: "高",
      driftMedium: "中",
      driftLow: "低",
      wfDecisionsList: "已敲定决策 ({n})",
      wfFogList: "待探索迷雾 ({n})",
      wfTicketsTitle: "探索决策单 ({n})",
      wfFrontierTag: "可认领前沿",
      wfClaimedTag: "已认领",
      wfBlockedTag: "被阻塞",
      designsTitle: "设计文档 ({n})",
      designsOrphan: "未关联需求",
      designsEmpty: "未配置 spec.large.designDir 或目录下无文档。",
      overLimitWarn: "超篇幅 ({n}/{m}行)",
      scratchTicketsTitle: "本地 Scratch 票据 ({n})",
      propMilestone: "里程碑",
      propEstimate: "估算点数",
      propSchedule: "排期",
      propParent: "父 Issue",
      subIssuesSec: "子任务 Sub-Issues ({c}/{t})",
      blockedBySec: "前置阻塞 Blocked By ({n})",
      blockingSec: "阻塞下游 Blocking ({n})",
      acEvidenceSec: "AC 证据与 PR 溯源 ({n})",
      bodyPreviewSec: "Issue 需求正文预览",
      docPreviewSec: "Markdown 文档正文预览",
      loadingDoc: "正在加载文档...",
      loadDocBtn: "加载正文",
      refreshIssueBtn: "同步 #{n}",
      postNoteTitle: "提交 Task Note / 里程碑说明",
      notePlaceholder: "**Done:** ...\n**Next:** ...\n**Blockers:** none",
      noteMilestoneLabel: "作为永久里程碑评论（--milestone）追加",
      postNoteBtn: "发布说明",
      noteErrorEmpty: "请填写非空的进度说明后再提交。",
      boardControlTitle: "GitHub 看板与标签操作",
      githubWriteDisabledHint: "当前为 GitHub 只读模式。如需在本地看板直接勾选 Issue AC、变更状态或写进度说明，请在 `.claude/qstack.json` 中设置 `dashboard.allowGitHubWrites: true`。",
      githubCheckboxEditableTag: "GitHub（可直接勾选）",
      createIssueBtn: "+ 新建 Issue",
      createIssueTitle: "创建 GitHub Issue",
      issueTitleLabel: "标题",
      issueTitlePlaceholder: "简明描述要解决的需求或问题",
      issueTitleError: "请输入 Issue 标题。",
      issueBodyLabel: "需求描述 / 验收标准 AC",
      issueBodyPlaceholder: "## What to build\n...\n\n## Acceptance Criteria\n- [ ] ...",
      issueLabelsLabel: "标签（逗号分隔）",
      issueLabelsPlaceholder: "enhancement, ready-for-agent",
      promoteToIssueBtn: "→ 转 Issue",
      editBtn: "编辑",
      saveBtn: "保存",
      inspectIssueBtn: "查看 #{n}",
      inspectSpecBtn: "查看 {id}",
      prConflictBadge: "合并冲突",
      dateSourceScheduled: "真实排期 ({s})",
      dateSourceEstimated: "估算排期",
      toastIssueSynced: "已刷新 #{n}",
      toastGhCbUpdated: "已更新 #{n} 中的 AC 勾选状态",
      toastBoardUpdated: "已更新 #{n} 的看板字段",
      toastNotePosted: "已在 #{n} 发布进度说明",
      toastLabelsUpdated: "已更新 #{n} 的标签",
      toastIssueCreated: "已创建 GitHub Issue #{n}",
      toastGhActionFail: "GitHub 操作失败: {e}",
      progSources: {
        closed: "已完成",
        "sub-issues+ac": "子任务 + AC",
        "sub-issues": "子任务",
        ac: "AC 勾选",
        "pr-merged": "PR 已合并",
        "pr-open": "PR 评审中",
        "pr-draft": "Draft PR",
        "in-progress": "进行中",
        todo: "未开始",
      },
    },
  };

  const DATA_ZH_MAP = {
    "All project tasks": "全项目任务",
    "14-day window": "近 14 天窗口",
    "Completed (Roadmap)": "已完成 (Roadmap)",
    "Remaining (Roadmap)": "待完成 (Roadmap)",
    "Planned Scope": "需求与任务池",
    "In Execution": "已进入执行",
    "PRs & Review": "PR 评审 / 合并",
    Delivered: "已交付完成",
    Unassigned: "未分配",
    "Not on the board": "未入看板",
    "No tracked tasks or specs": "暂无追踪任务或需求",
  };

  const state = {
    lang: getSavedLang(),
    activeTab: "overview",
    sampleMode: false,
    search: "",
    searchOpen: false,
    searchActiveIdx: -1,
    burndownMode: "burndown",
    ganttFilter: "all",
    completionFilter: "all",
    statusFilter: "all",
    sprintFilter: "all",
    assigneeFilter: "all",
    labelFilter: "all",
    milestoneFilter: "all",
    hideWayfinder: false,
    sortBy: "number",
    boardView: "kanban",
    epicsShowClosed: false,
    epicsExpanded: new Set(),
    specTab: "items",
    specFilter: "unfinished",
    specSourceFilter: "all",
    specAreaFilter: "all",
    specOnlyUncheckedAc: false,
    specSortBy: "urgency",
    acQueueFilter: "all",
    acQueueShowChecked: false,
    todoFilter: "open",
    todoDraftRef: "",
    editingTodoId: null,
    busy: false,
  };

  function tr(key, vars) {
    const dict = I18N[state.lang] || I18N.en;
    let val = dict[key];
    if (val === undefined) val = I18N.en[key] !== undefined ? I18N.en[key] : key;
    if (typeof val !== "string" || !vars) return val;
    return val.replace(/\{(\w+)\}/g, (_m, k) => (vars[k] !== undefined && vars[k] !== null ? String(vars[k]) : ""));
  }

  function locData(raw) {
    if (state.lang !== "zh" || typeof raw !== "string") return raw;
    return DATA_ZH_MAP[raw] || raw;
  }

  /* ---- Safe DOM Builders (createElement + textContent only) ---- */
  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v === null || v === undefined || v === false) continue;
        if (k === "className") node.className = String(v);
        else if (k === "textContent") node.textContent = String(v);
        else if (k === "style" && typeof v === "object") {
          for (const [sk, sv] of Object.entries(v)) {
            if (sk.startsWith("--")) node.style.setProperty(sk, String(sv));
            else node.style[sk] = String(sv);
          }
        } else if (k.startsWith("on") && typeof v === "function") {
          node.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (v === true) {
          node.setAttribute(k, "");
        } else {
          node.setAttribute(k, String(v));
        }
      }
    }
    for (const child of children) {
      if (child === null || child === undefined || child === false) continue;
      if (Array.isArray(child)) {
        for (const nested of child) {
          if (nested !== null && nested !== undefined && nested !== false) {
            node.appendChild(
              typeof nested === "string" || typeof nested === "number"
                ? document.createTextNode(String(nested))
                : nested
            );
          }
        }
      } else if (typeof child === "string" || typeof child === "number") {
        node.appendChild(document.createTextNode(String(child)));
      } else {
        node.appendChild(child);
      }
    }
    return node;
  }

  function svgEl(tag, attrs, ...children) {
    const node = document.createElementNS(SVG_NS, tag);
    if (attrs) {
      for (const [k, v] of Object.entries(attrs)) {
        if (v !== null && v !== undefined) node.setAttribute(k, String(v));
      }
    }
    for (const child of children) {
      if (child) node.appendChild(child);
    }
    return node;
  }

  function clearNode(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
  }

  function safeHref(raw) {
    if (typeof raw !== "string") return null;
    const trimmed = raw.trim();
    return /^https?:\/\//i.test(trimmed) ? trimmed : null;
  }

  function safeLink(text, url, className) {
    const href = safeHref(url);
    if (!href) return el("span", { className }, text);
    return el("a", { href, target: "_blank", rel: "noopener noreferrer", className }, text);
  }

  function toneColor(tone) {
    const map = {
      ok: "var(--ok)",
      warn: "var(--warn)",
      info: "var(--info)",
      danger: "var(--danger)",
      violet: "var(--violet)",
      accent: "var(--accent)",
      muted: "var(--neutral)",
    };
    return map[tone] || "var(--accent)";
  }

  function statusIcon(bucket) {
    if (bucket === "completed") {
      return svgEl(
        "svg",
        { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
        svgEl("circle", { cx: "8", cy: "8", r: "6.2", fill: "var(--ok)" }),
        svgEl("path", { d: "M5.4 8.2 7.1 9.9 10.8 6.2", stroke: "#fff", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" })
      );
    }
    if (bucket === "in_progress") {
      return svgEl(
        "svg",
        { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
        svgEl("circle", { cx: "8", cy: "8", r: "6", stroke: "var(--warn)", "stroke-width": "1.6" }),
        svgEl("path", { d: "M8 4.4A3.6 3.6 0 0 1 11.6 8H8V4.4Z", fill: "var(--warn)" })
      );
    }
    return svgEl(
      "svg",
      { class: "icon icon-sm", viewBox: "0 0 16 16", fill: "none", "aria-hidden": "true" },
      svgEl("circle", { cx: "8", cy: "8", r: "6", stroke: "var(--text-muted)", "stroke-width": "1.5", "stroke-dasharray": "2.4 2.2" })
    );
  }

  /* ---- Interactive Floating Chart Tooltip ---- */
  function showChartTooltip(e, title, lines) {
    const tip = document.getElementById("chart-tooltip");
    if (!tip) return;
    clearNode(tip);
    if (title) tip.appendChild(el("div", { className: "chart-tooltip-title" }, title));
    const list = Array.isArray(lines) ? lines : [lines];
    for (const line of list) {
      if (line) tip.appendChild(el("div", { className: "chart-tooltip-body" }, line));
    }
    tip.hidden = false;
    positionChartTooltip(e, tip);
  }

  function positionChartTooltip(e, tip) {
    const pad = 14;
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const rect = tip.getBoundingClientRect();
    let x = (e.clientX || 0) + pad;
    let y = (e.clientY || 0) + pad;
    if (x + rect.width + 12 > vw) x = Math.max(8, (e.clientX || 0) - rect.width - pad);
    if (y + rect.height + 12 > vh) y = Math.max(8, (e.clientY || 0) - rect.height - pad);
    tip.style.left = `${x}px`;
    tip.style.top = `${y}px`;
  }

  function hideChartTooltip() {
    const tip = document.getElementById("chart-tooltip");
    if (tip) tip.hidden = true;
  }

  function attachTooltip(node, title, lines) {
    node.addEventListener("pointerenter", (e) => showChartTooltip(e, title, lines));
    node.addEventListener("pointermove", (e) => {
      const tip = document.getElementById("chart-tooltip");
      if (tip && !tip.hidden) positionChartTooltip(e, tip);
    });
    node.addEventListener("pointerleave", hideChartTooltip);
    node.addEventListener("blur", hideChartTooltip);
    return node;
  }

  function formatTime(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (Number.isNaN(d.getTime())) return String(iso);
      return d.toLocaleString(state.lang === "zh" ? "zh-CN" : "en-US", {
        month: state.lang === "zh" ? "2-digit" : "short",
        day: state.lang === "zh" ? "2-digit" : "numeric",
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      });
    } catch (_e) {
      return String(iso);
    }
  }

  function renderFormattedNote(text) {
    const box = el("div", { className: "note-box" });
    const lines = String(text || "").split(/\r?\n/);
    lines.forEach((line, idx) => {
      if (idx > 0) box.appendChild(document.createElement("br"));
      const parts = line.split(/(\*\*[^*]+\*\*)/g);
      for (const part of parts) {
        if (part.length > 4 && part.startsWith("**") && part.endsWith("**")) {
          box.appendChild(el("strong", null, part.slice(2, -2)));
        } else if (part) {
          box.appendChild(document.createTextNode(part));
        }
      }
    });
    return box;
  }

  function formatPct(pct) {
    return pct === null || pct === undefined ? "—" : `${pct}%`;
  }

  function progressSourceLabel(src) {
    const dict = (I18N[state.lang] || I18N.en).progSources;
    return dict[src] || src || "";
  }

  function pillForStatus(status, completed) {
    if (completed) return el("span", { className: "pill pill-ok" }, el("span", { className: "pill-dot", style: { background: "var(--ok)" } }), status || "Done");
    const lower = String(status || "").toLowerCase();
    if (lower.includes("progress") || lower.includes("review") || lower.includes("doing")) {
      return el("span", { className: "pill pill-warn" }, el("span", { className: "pill-dot", style: { background: "var(--warn)" } }), status);
    }
    if (lower.includes("block") || lower.includes("fail")) {
      return el("span", { className: "pill pill-danger" }, el("span", { className: "pill-dot", style: { background: "var(--danger)" } }), status);
    }
    return el("span", { className: "pill" }, el("span", { className: "pill-dot", style: { background: "var(--text-muted)" } }), status || "Todo");
  }

  function pillForPrChecks(checks) {
    if (!checks || checks.state === "none") return null;
    if (checks.state === "pass") return el("span", { className: "pill pill-ok" }, `CI ${checks.pass}/${checks.total}`);
    if (checks.state === "fail") return el("span", { className: "pill pill-danger" }, state.lang === "zh" ? `CI ${checks.fail} 失败` : `CI ${checks.fail} failed`);
    return el("span", { className: "pill pill-warn" }, state.lang === "zh" ? `CI ${checks.pending} 运行中` : `CI ${checks.pending} pending`);
  }

  function pillForWorktreeStatus(status) {
    if (status === "REMOVABLE") return el("span", { className: "pill pill-ok" }, "REMOVABLE");
    if (status === "DESKTOP-APP") return el("span", { className: "pill pill-violet" }, "DESKTOP-APP");
    if (status === "MISSING") return el("span", { className: "pill pill-danger" }, "MISSING");
    return el("span", { className: "pill pill-warn" }, "KEEP");
  }

  function pillForAutopilotStatus(status) {
    if (status === "running") return el("span", { className: "pill pill-ok" }, el("span", { className: "pill-dot", style: { background: "var(--ok)" } }), "running");
    if (status === "completed") return el("span", { className: "pill pill-ok" }, "completed");
    if (status === "paused" || status === "parked") return el("span", { className: "pill pill-warn" }, status);
    return el("span", { className: "pill pill-danger" }, status || "unknown");
  }

  function barRow(label, rightText, pct, variantClass, medium) {
    const safePct = Math.max(0, Math.min(100, Number(pct || 0)));
    return el(
      "div",
      { className: "bar-row" },
      el("div", { className: "bar-head" }, el("span", null, label), el("span", { className: "mono num" }, rightText)),
      el(
        "div",
        {
          className: `bar-track ${medium ? "bar-track-md" : ""}`.trim(),
          role: "progressbar",
          "aria-valuenow": safePct,
          "aria-valuemin": 0,
          "aria-valuemax": 100,
          "aria-label": label,
        },
        el("div", { className: `bar-fill ${variantClass || ""}`.trim(), style: { inlineSize: `${safePct}%` } })
      )
    );
  }

  function copyCommand(cmdText, label) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(cmdText).then(
        () => showToast(tr("toastCopied", { lbl: label || (state.lang === "zh" ? "命令" : "command") }), "ok"),
        () => showToast(tr("toastCopyFail"), "warn")
      );
    } else {
      showToast(cmdText, "warn");
    }
  }

  /* ---- Notifications ---- */
  function announceSR(message) {
    if (typeof document.ariaNotify === "function") {
      try { document.ariaNotify(message); return; } catch (_e) {}
    }
    const region = document.getElementById("sr-announce");
    if (region) {
      region.textContent = "";
      window.setTimeout(() => { region.textContent = message; }, 20);
    }
  }

  function showToast(message, level) {
    if (document.querySelector("dialog[open]")) {
      announceSR(message);
      return;
    }
    const container = document.getElementById("toast-region");
    if (!container) return;
    const toast = el(
      "div",
      { className: `toast toast-${level || "ok"}` },
      el("span", null, message),
      el("button", { type: "button", className: "btn btn-ghost btn-sm", "aria-label": tr("close"), onClick: () => toast.remove() }, "×")
    );
    container.appendChild(toast);
    announceSR(message);
    const scheduleDismiss = () => {
      window.setTimeout(() => {
        if (toast.contains(document.activeElement)) {
          toast.addEventListener("focusout", scheduleDismiss, { once: true });
          return;
        }
        toast.remove();
      }, 4200);
    };
    scheduleDismiss();
  }

  function smoothPath(pts) {
    if (!pts.length) return "";
    if (pts.length === 1) return `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    let d = `M${pts[0].x.toFixed(1)},${pts[0].y.toFixed(1)}`;
    for (let i = 0; i < pts.length - 1; i++) {
      const p0 = pts[i];
      const p1 = pts[i + 1];
      const mx = ((p0.x + p1.x) / 2).toFixed(1);
      d += ` C${mx},${p0.y.toFixed(1)} ${mx},${p1.y.toFixed(1)} ${p1.x.toFixed(1)},${p1.y.toFixed(1)}`;
    }
    return d;
  }

  /* ---- Built-in Sample Preview Dataset (bilingual) ---- */
  function buildSampleSnapshot(base, lang) {
    const zh = lang === "zh";
    const today = new Date();
    const fmtD = (offset) => new Date(today.getTime() + offset * 86400000).toISOString().slice(0, 10);
    const sprintName = "Cycle 24 · Q4 Delivery";
    const series = [];
    const totalScope = 12;
    const remainCurve = [12, 12, 11, 10, 10, 9, 8, 7, 6, 5, null, null, null, null];
    for (let i = 0; i < 14; i++) {
      const rem = remainCurve[i];
      const dateStr = fmtD(i - 9);
      series.push({
        date: dateStr,
        label: dateStr.slice(5),
        ideal: Number((totalScope * (1 - i / 13)).toFixed(2)),
        remaining: rem,
        completed: rem === null ? null : totalScope - rem,
        scope: i < 3 ? 10 : totalScope,
        isToday: i === 9,
        isFuture: i > 9,
      });
    }

    const tasks = [
      { number: 142, title: zh ? "重构项目管理展示中心与甘特排期视图" : "Visual PM Studio: Gantt timeline, burndown & delivery insights", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "frontend", color: "5e6ad2" }, { name: "design", color: "7c3aed" }], createdAt: `${fmtD(-7)}T09:00:00Z`, updatedAt: `${fmtD(0)}T08:00:00Z`, closedAt: null, subIssues: { total: 4, completed: 3, pct: 75 }, acceptanceCriteria: { total: 4, completed: 3, pct: 75, items: [{ checked: true, text: zh ? "Linear 风格侧边栏与一体化指标带" : "Linear-style workspace rail & unified metrics strip" }, { checked: true, text: zh ? "平滑燃尽/燃起图与甘特排期" : "Smooth burndown/burnup & interactive Gantt timeline" }, { checked: true, text: zh ? "右侧滑出详情抽屉" : "Right-side slide-over inspector drawer" }, { checked: false, text: zh ? "静态单页 CI 自动发布" : "Automated CI static HTML export" }] }, latestStatusNote: { author: "jackqin", updatedAt: `${fmtD(0)}T08:00:00Z`, body: zh ? "**Done:** 完成 App Shell 视觉重构与 9 类项目管理图表。\n**Next:** 接入项目 CI 自动构建快照。" : "**Done:** Completed App Shell redesign and all 9 SVG PM charts.\n**Next:** Wire optional CI snapshot export workflow." }, milestones: [{ author: "jackqin", updatedAt: `${fmtD(-2)}T16:00:00Z`, body: zh ? "设计评审通过，确认零外部依赖方案。" : "Design review approved — zero external runtime dependencies." }], linkedPrs: [{ number: 208, title: "feat(dashboard): Linear-inspired visual studio", state: "OPEN", url: "", headRefName: "142-dashboard-ui", isDraft: false, checks: { state: "pass", pass: 6, fail: 0, pending: 0, total: 6 } }], worktree: { path: ".worktree/142-dashboard-ui", branch: "142-dashboard-ui", status: "KEEP", dirty: 2, ahead: 3 }, workFolder: { path: ".work/142", archived: false, fileCount: 3, files: ["plan.md", "decisions.tsv", "notes.md"], hasTrail: true, trailRowCount: 6 }, reqDoc: { id: "REQ-142", path: "docs/requirements/dashboard/studio.md", title: "REQ-142 Visual PM Studio" }, tier: "large", progressPct: 75, progressSource: "sub-issues+ac", bucket: "in_progress", completed: false },
      { number: 145, title: zh ? "GitHub Projects v2 分页缓存与速率保护" : "GitHub Projects v2 pagination cache & rate-limit guard", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["lin"], labels: [{ name: "backend", color: "0284c7" }], createdAt: `${fmtD(-5)}T10:00:00Z`, updatedAt: `${fmtD(-1)}T11:00:00Z`, closedAt: null, subIssues: { total: 2, completed: 1, pct: 50 }, acceptanceCriteria: { total: 2, completed: 1, pct: 50, items: [{ checked: true, text: zh ? "GraphQL 单次聚合状态与 Sprint" : "Single-pass GraphQL board + sprint lookup" }, { checked: false, text: zh ? "降级至 gh issue list 回归测试" : "Offline fallback regression coverage" }] }, latestStatusNote: { author: "lin", updatedAt: `${fmtD(-1)}T11:00:00Z`, body: zh ? "**Done:** GraphQL 查询上线。\n**Next:** 补全断网降级单测。" : "**Done:** GraphQL single-pass fetch landed.\n**Next:** Add timeout fallback unit tests." }, milestones: [], linkedPrs: [{ number: 211, title: "perf: single-pass board query", state: "OPEN", url: "", headRefName: "145-board-cache", isDraft: true, checks: { state: "pending", pass: 3, fail: 0, pending: 1, total: 4 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 50, progressSource: "sub-issues+ac", bucket: "in_progress", completed: false },
      { number: 149, title: zh ? "Autopilot 跨模型 Trail 审计汇总面板" : "Cross-model Autopilot decision trail audit summary panel", state: "OPEN", url: "", boardStatus: "In Progress", sprint: sprintName, assignees: ["maya"], labels: [{ name: "ai", color: "7c3aed" }], createdAt: `${fmtD(-4)}T09:00:00Z`, updatedAt: `${fmtD(0)}T07:30:00Z`, closedAt: null, subIssues: { total: 3, completed: 2, pct: 67 }, acceptanceCriteria: { total: 0, completed: 0, pct: null, items: [] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: { id: "REQ-149", path: "docs/requirements/autopilot/trail-audit.md", title: "REQ-149 Cross-Model Trail Audit" }, tier: "large", progressPct: 67, progressSource: "sub-issues", bucket: "in_progress", completed: false },
      { number: 153, title: zh ? "支持导出多项目 Portfolio 聚合周报" : "Multi-repo portfolio weekly digest & print stylesheet", state: "OPEN", url: "", boardStatus: "Todo", sprint: sprintName, assignees: ["maya"], labels: [{ name: "design", color: "7c3aed" }], createdAt: `${fmtD(-2)}T09:00:00Z`, updatedAt: `${fmtD(-1)}T09:00:00Z`, closedAt: null, subIssues: { total: 0, completed: 0, pct: null }, acceptanceCriteria: { total: 2, completed: 0, pct: 0, items: [{ checked: false, text: zh ? "多项目配置索引" : "Multi-repo config index" }, { checked: false, text: zh ? "打印样式优化" : "Print-optimized layout" }] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 0, progressSource: "ac", bucket: "todo", completed: false },
      { number: 156, title: zh ? "GitHub Actions 自动刷新 docs/progress.html" : "GitHub Actions auto-publish for static docs/progress.html", state: "OPEN", url: "", boardStatus: "Todo", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "infra", color: "d97706" }], createdAt: `${fmtD(-1)}T09:00:00Z`, updatedAt: `${fmtD(0)}T06:00:00Z`, closedAt: null, subIssues: { total: 0, completed: 0, pct: null }, acceptanceCriteria: { total: 0, completed: 0, pct: null, items: [] }, latestStatusNote: null, milestones: [], linkedPrs: [], worktree: null, workFolder: null, reqDoc: null, tier: "small", progressPct: 0, progressSource: "todo", bucket: "todo", completed: false },
      { number: 138, title: zh ? "SHA 绑定 Evidence 账本与 patch-id 延续" : "SHA-bound evidence ledger with clean-rebase patch-id carry", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["lin"], labels: [{ name: "backend", color: "0284c7" }, { name: "security", color: "e11d48" }], createdAt: `${fmtD(-11)}T09:00:00Z`, updatedAt: `${fmtD(-2)}T14:00:00Z`, closedAt: `${fmtD(-2)}T14:00:00Z`, subIssues: { total: 3, completed: 3, pct: 100 }, acceptanceCriteria: { total: 3, completed: 3, pct: 100, items: [{ checked: true, text: "Exact SHA matching" }, { checked: true, text: "Clean rebase patch-id carry" }, { checked: true, text: "merge-watch gate enforcement" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 201, title: "feat: SHA-bound evidence ledger", state: "MERGED", url: "", headRefName: "138-evidence", isDraft: false, checks: { state: "pass", pass: 6, fail: 0, pending: 0, total: 6 } }], worktree: null, workFolder: null, reqDoc: { id: "REQ-138", path: "docs/requirements/core/evidence.md", title: "REQ-138 Evidence Ledger" }, tier: "large", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
      { number: 131, title: zh ? "Worktree 安全清扫与 Desktop App 隔离保护" : "Guarded worktree sweep with Claude Desktop isolation", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["jackqin"], labels: [{ name: "infra", color: "d97706" }], createdAt: `${fmtD(-13)}T09:00:00Z`, updatedAt: `${fmtD(-4)}T12:00:00Z`, closedAt: `${fmtD(-4)}T12:00:00Z`, subIssues: { total: 2, completed: 2, pct: 100 }, acceptanceCriteria: { total: 2, completed: 2, pct: 100, items: [{ checked: true, text: "Classify REMOVABLE vs KEEP" }, { checked: true, text: "Never touch .claude/worktrees/*" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 194, title: "feat: guarded worktree sweep", state: "MERGED", url: "", headRefName: "131-sweep", isDraft: false, checks: { state: "pass", pass: 5, fail: 0, pending: 0, total: 5 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
      { number: 124, title: zh ? "多模型交叉评审路由器（Codex / Claude / AGY）" : "Multi-model peer review router (Codex / Claude / AGY)", state: "CLOSED", url: "", boardStatus: "Done", sprint: sprintName, assignees: ["maya"], labels: [{ name: "ai", color: "7c3aed" }], createdAt: `${fmtD(-16)}T09:00:00Z`, updatedAt: `${fmtD(-6)}T18:00:00Z`, closedAt: `${fmtD(-6)}T18:00:00Z`, subIssues: { total: 3, completed: 3, pct: 100 }, acceptanceCriteria: { total: 2, completed: 2, pct: 100, items: [{ checked: true, text: "Parallel reviewer dispatch" }, { checked: true, text: "Live CLI --probe health check" }] }, latestStatusNote: null, milestones: [], linkedPrs: [{ number: 189, title: "feat: multi-model peer reviewers", state: "MERGED", url: "", headRefName: "124-reviewers", isDraft: false, checks: { state: "pass", pass: 5, fail: 0, pending: 0, total: 5 } }], worktree: null, workFolder: null, reqDoc: null, tier: "medium", progressPct: 100, progressSource: "closed", bucket: "completed", completed: true },
    ];

    const heatDays = [];
    for (let i = 0; i < 84; i++) {
      const seed = (i * 17 + 7) % 11;
      const tot = i > 79 ? 0 : (seed > 7 ? 5 : seed > 4 ? 3 : seed > 2 ? 1 : 0);
      heatDays.push({
        date: fmtD(i - 79),
        weekday: i % 7,
        weekIdx: Math.floor(i / 7),
        commits: tot,
        events: tot ? Math.ceil(tot / 2) : 0,
        total: tot,
        level: tot === 0 ? 0 : tot === 1 ? 1 : tot <= 3 ? 2 : tot <= 4 ? 3 : 4,
        isFuture: i > 79,
      });
    }

    return {
      ...base,
      project: {
        ...(base.project || {}),
        title: `${(base.project && base.project.title) || "qstack"} · ${zh ? "示例预览" : "Sample"}`,
        currentSprint: sprintName,
        sections: ["overview", "timeline", "board", "specs", "workspace", "metrics"],
      },
      warnings: [],
      summary: {
        overallProgressPct: 58,
        overallBasis: zh ? "7/12 项已完成" : "7/12 items completed",
        tasks: { total: 8, completed: 3, incomplete: 5, inProgress: 3, todo: 2, completionPct: 38, byStatus: { "In Progress": 3, Todo: 2, Done: 3 } },
        currentSprint: { name: sprintName, total: 12, completed: 7, incomplete: 5, inProgress: 3, todo: 2, completionPct: 58 },
        acceptanceCriteria: { total: 15, completed: 11, completionPct: 73 },
        specs: { total: 3, completed: 1, inProgress: 2, planned: 0, completionPct: 33, designCount: 2, adrCount: 3, acTotal: 11, acCompleted: 8, acPct: 73 },
        roadmap: { configured: true, file: "docs/ROADMAP.md", phaseCount: 3, total: 8, completed: 5, completionPct: 63 },
        prs: { open: 2, draft: 1, merged: 6, ciPass: 1, ciFail: 0, ciPending: 1 },
        workspace: { ...(base.summary && base.summary.workspace ? base.summary.workspace : {}), worktreesTotal: 2, worktreesRemovable: 1, worktreesKeep: 1, worktreesDesktop: 0, autopilotRunning: 1, autopilotTotal: 2, evidenceTotal: 12, evidenceHeadOk: true },
      },
      filters: {
        statuses: ["In Progress", "Todo", "Done"],
        sprints: [sprintName],
        assignees: ["jackqin", "lin", "maya"],
        labels: ["ai", "backend", "design", "frontend", "infra", "security"],
      },
      tasks,
      specs: {
        configured: true,
        requirementDir: "docs/requirements",
        designDir: "docs/designs",
        adrDir: "docs/adr",
        maxRequirementLines: 400,
        maxDesignLines: 800,
        requirements: [
          { id: "REQ-142", title: "REQ-142 Visual PM Studio", path: "docs/requirements/dashboard/studio.md", area: "dashboard", issue: 142, status: "in_progress", lines: 218, maxLines: 400, overMaxLines: false, design: { path: "docs/designs/studio.md", exists: true, lines: 310 }, acceptanceCriteria: { total: 4, completed: 3, pct: 75, items: tasks[0].acceptanceCriteria.items }, linkedIssue: { number: 142, state: "OPEN", boardStatus: "In Progress", url: "" } },
          { id: "REQ-149", title: "REQ-149 Cross-Model Trail Audit", path: "docs/requirements/autopilot/trail-audit.md", area: "autopilot", issue: 149, status: "in_progress", lines: 184, maxLines: 400, overMaxLines: false, design: { path: "docs/designs/trail-audit.md", exists: true, lines: 240 }, acceptanceCriteria: { total: 3, completed: 2, pct: 67, items: [{ checked: true, text: "TSV schema verifier" }, { checked: true, text: "Commit SHA reachability" }, { checked: false, text: "Cross-vendor report UI" }] }, linkedIssue: { number: 149, state: "OPEN", boardStatus: "In Progress", url: "" } },
          { id: "REQ-138", title: "REQ-138 Evidence Ledger", path: "docs/requirements/core/evidence.md", area: "core", issue: 138, status: "completed", lines: 162, maxLines: 400, overMaxLines: false, design: null, acceptanceCriteria: { total: 3, completed: 3, pct: 100, items: tasks[5].acceptanceCriteria.items }, linkedIssue: { number: 138, state: "CLOSED", boardStatus: "Done", url: "" } },
        ],
        designs: [{ title: "Visual Studio Architecture", path: "docs/designs/studio.md", lines: 310, maxLines: 800, overMaxLines: false, linkedFromReq: true }],
        adrs: [
          { title: "ADR-001 Zero-Dependency Stdlib Runtime", path: "docs/adr/001-stdlib.md", status: "Accepted" },
          { title: "ADR-002 SHA-Bound Evidence & Patch-ID Carry", path: "docs/adr/002-evidence.md", status: "Accepted" },
          { title: "ADR-003 Loopback CSRF & Nonce CSP", path: "docs/adr/003-dashboard-sec.md", status: "Accepted" },
        ],
      },
      roadmap: {
        configured: true,
        file: "docs/ROADMAP.md",
        total: 8,
        completed: 5,
        pct: 63,
        phases: [
          { name: zh ? "Phase 1 · 基础设施与核心门禁" : "Phase 1 · Core CLI & Guardrails", total: 3, completed: 3, pct: 100, items: [{ title: zh ? "四层配置合并与 doctor 校验" : "4-layer config merge & doctor validation", done: true }, { title: zh ? "SHA 绑定 Evidence 与 patch-id 延续" : "SHA-bound evidence ledger & patch-id carry", done: true }, { title: zh ? "Worktree 安全清扫" : "Guarded worktree sweep", done: true }] },
          { name: zh ? "Phase 2 · 可视化项目管理中心" : "Phase 2 · Project Management Studio", total: 3, completed: 2, pct: 67, items: [{ title: zh ? "冲刺燃尽/燃起与活跃热力图" : "Cycle burndown/burnup & 12-week heatmap", done: true }, { title: zh ? "交互甘特排期与交付漏斗" : "Interactive Gantt timeline & delivery funnel", done: true }, { title: zh ? "单文件静态页导出与 CI 集成" : "Static HTML export CI integration", done: false, tag: "P1" }] },
          { name: zh ? "Phase 3 · 跨项目 Portfolio 视图" : "Phase 3 · Multi-Repo Portfolio", total: 2, completed: 0, pct: 0, items: [{ title: zh ? "多仓库进度聚合索引" : "Cross-repo progress aggregator", done: false }, { title: zh ? "周期健康度自动周报" : "Automated weekly health digest", done: false }] },
        ],
      },
      wayfinder: {
        maps: [{ number: 120, title: "Q4 Architecture Evolution Map", state: "OPEN", url: "", destination: zh ? "打通从需求探索、自主执行到可视化交付的端到端研发闭环。" : "Unify discovery, autonomous execution, and visual delivery tracking into one zero-dependency loop.", decisionsCount: 5, fogCount: 2, outOfScopeCount: 1, subIssues: { total: 7, completed: 5, pct: 71 } }],
        tickets: [],
      },
      charts: {
        sprintWindow: { name: sprintName, startDate: fmtD(-9), endDate: fmtD(4), today: fmtD(0), daysTotal: 14, daysElapsed: 10, timePct: 71, isSprint: true },
        burndown: { scopeName: sprintName, totalScope: 12, completedNow: 7, remainingNow: 5, series },
        gantt: {
          minDate: fmtD(-16),
          maxDate: fmtD(6),
          today: fmtD(0),
          todayPct: 72.7,
          ticks: [0, 20, 40, 60, 80, 100].map((p) => ({ date: fmtD(Math.round(-16 + (22 * p) / 100)), label: fmtD(Math.round(-16 + (22 * p) / 100)).slice(5).replace("-", "/"), pct: p })),
          items: [
            { kind: "task", id: "#142", issueNumber: 142, title: tasks[0].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-7), endDate: fmtD(4), startPct: 40.9, widthPct: 50, progressPct: 75, assignees: ["jackqin"] },
            { kind: "task", id: "#145", issueNumber: 145, title: tasks[1].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-5), endDate: fmtD(4), startPct: 50.0, widthPct: 41, progressPct: 50, assignees: ["lin"] },
            { kind: "task", id: "#149", issueNumber: 149, title: tasks[2].title, group: sprintName, status: "In Progress", bucket: "in_progress", startDate: fmtD(-4), endDate: fmtD(5), startPct: 54.5, widthPct: 40, progressPct: 67, assignees: ["maya"] },
            { kind: "task", id: "#153", issueNumber: 153, title: tasks[3].title, group: sprintName, status: "Todo", bucket: "todo", startDate: fmtD(-2), endDate: fmtD(6), startPct: 63.6, widthPct: 36, progressPct: 10, assignees: ["maya"] },
            { kind: "roadmap", id: "M2", issueNumber: null, title: zh ? "Phase 2 · 可视化项目管理中心" : "Phase 2 · Project Management Studio", group: "Roadmap", status: "In Progress", bucket: "in_progress", startDate: fmtD(-8), endDate: fmtD(4), startPct: 36.4, widthPct: 54.5, progressPct: 67, assignees: [] },
            { kind: "task", id: "#138", issueNumber: 138, title: tasks[5].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-11), endDate: fmtD(-2), startPct: 22.7, widthPct: 40.9, progressPct: 100, assignees: ["lin"] },
            { kind: "task", id: "#131", issueNumber: 131, title: tasks[6].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-13), endDate: fmtD(-4), startPct: 13.6, widthPct: 40.9, progressPct: 100, assignees: ["jackqin"] },
            { kind: "task", id: "#124", issueNumber: 124, title: tasks[7].title, group: sprintName, status: "Done", bucket: "completed", startDate: fmtD(-16), endDate: fmtD(-6), startPct: 0, widthPct: 45.5, progressPct: 100, assignees: ["maya"] },
          ],
        },
        statusDonut: [
          { name: "Done", count: 3, pct: 38, tone: "ok" },
          { name: "In Progress", count: 3, pct: 38, tone: "warn" },
          { name: "Todo", count: 2, pct: 25, tone: "info" },
        ],
        funnel: [
          { stage: "Planned Scope", count: 12, pct: 100, tone: "violet", hint: zh ? "任务 8 · Specs 3 · Roadmap 8" : "8 tasks · 3 specs · 8 roadmap" },
          { stage: "In Execution", count: 9, pct: 75, tone: "info", hint: zh ? "进行中 3 · 已完成 6" : "3 in progress · 6 completed" },
          { stage: "PRs & Review", count: 8, pct: 67, tone: "warn", hint: zh ? "开放 PR 2 · 已合并 6" : "2 open · 6 merged" },
          { stage: "Delivered", count: 7, pct: 58, tone: "ok", hint: zh ? "周期完成率 58%" : "58% cycle completion" },
        ],
        velocity: [
          { week: "W41", startDate: fmtD(-49), created: 4, completed: 3, prsMerged: 3, commits: 14 },
          { week: "W42", startDate: fmtD(-42), created: 5, completed: 4, prsMerged: 4, commits: 19 },
          { week: "W43", startDate: fmtD(-35), created: 3, completed: 4, prsMerged: 3, commits: 16 },
          { week: "W44", startDate: fmtD(-28), created: 6, completed: 5, prsMerged: 5, commits: 24 },
          { week: "W45", startDate: fmtD(-21), created: 4, completed: 4, prsMerged: 4, commits: 21 },
          { week: "W46", startDate: fmtD(-14), created: 5, completed: 6, prsMerged: 5, commits: 27 },
          { week: "W47", startDate: fmtD(-7), created: 6, completed: 5, prsMerged: 6, commits: 31 },
          { week: "W48", startDate: fmtD(0), created: 3, completed: 4, prsMerged: 4, commits: 22 },
        ],
        workload: [
          { assignee: "jackqin", total: 3, completed: 1, inProgress: 1, todo: 1, completionPct: 33 },
          { assignee: "maya", total: 3, completed: 1, inProgress: 1, todo: 1, completionPct: 33 },
          { assignee: "lin", total: 2, completed: 1, inProgress: 1, todo: 0, completionPct: 50 },
        ],
        byLabel: [
          { name: "backend", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "ai", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "infra", total: 2, completed: 1, incomplete: 1, completionPct: 50 },
          { name: "design", total: 2, completed: 0, incomplete: 2, completionPct: 0 },
          { name: "frontend", total: 1, completed: 0, incomplete: 1, completionPct: 0 },
          { name: "security", total: 1, completed: 1, incomplete: 0, completionPct: 100 },
        ],
        byArea: [
          { name: "core", total: 1, completed: 1, inProgress: 0, planned: 0, completionPct: 100 },
          { name: "dashboard", total: 1, completed: 0, inProgress: 1, planned: 0, completionPct: 0 },
          { name: "autopilot", total: 1, completed: 0, inProgress: 1, planned: 0, completionPct: 0 },
        ],
        heatmap: { weeks: 12, totalActivity: 174, totalCommits: 128, totalEvents: 46, maxDaily: 6, days: heatDays },
      },
    };
  }

  function toggleSampleMode(forceVal) {
    state.sampleMode = forceVal !== undefined ? Boolean(forceVal) : !state.sampleMode;
    snapshot = state.sampleMode ? buildSampleSnapshot(liveSnapshot, state.lang) : liveSnapshot;
    renderAll();
    showToast(state.sampleMode ? tr("toastSampleOn") : tr("toastSampleOff"), "ok");
  }

  function setLanguage(nextLang, silent) {
    state.lang = nextLang === "zh" ? "zh" : "en";
    document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
    try { localStorage.setItem(LANG_KEY, state.lang); } catch (_e) {}
    if (state.sampleMode) snapshot = buildSampleSnapshot(liveSnapshot, state.lang);
    renderAll();
    if (!silent) showToast(state.lang === "zh" ? tr("toastLangZh") : tr("toastLangEn"), "ok");
  }

  /* ---- Dark Mode Toggle (per dark-mode-toggle) ---- */
  function initThemeToggle() {
    const meta = document.querySelector('meta[name="color-scheme"]');
    const btn = document.getElementById("theme-toggle-btn");
    if (!meta || !btn) return;

    const getSystem = () => (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const getStored = () => {
      try {
        const val = localStorage.getItem(THEME_KEY);
        return val === "light" || val === "dark" ? val : null;
      } catch (_e) { return null; }
    };
    const apply = (stored) => { meta.content = stored || "light dark"; };

    btn.addEventListener("click", () => {
      const cur = getStored() || getSystem();
      const target = cur === "dark" ? "light" : "dark";
      const sys = getSystem();
      if (target === sys) {
        try { localStorage.removeItem(THEME_KEY); } catch (_e) {}
        apply(null);
        showToast(tr("toastThemeSys"), "ok");
      } else {
        try { localStorage.setItem(THEME_KEY, target); } catch (_e) {}
        apply(target);
        showToast(target === "dark" ? tr("toastThemeDark") : tr("toastThemeLight"), "ok");
      }
    });

    window.addEventListener("storage", (e) => {
      if (e.key === THEME_KEY) apply(e.newValue === "light" || e.newValue === "dark" ? e.newValue : null);
      if (e.key === LANG_KEY) setLanguage(e.newValue === "zh" ? "zh" : "en", true);
    });
  }

  /* ---- Dialog Fallbacks ---- */
  function initDialogFallbacks() {
    if (!("closedBy" in HTMLDialogElement.prototype)) {
      const outside = (e, dialog) => {
        const r = dialog.getBoundingClientRect();
        return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
      };
      for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
        let pressedOutside = false;
        dialog.addEventListener("pointerdown", (e) => { pressedOutside = outside(e, dialog); });
        dialog.addEventListener("pointerup", (e) => {
          if (pressedOutside && outside(e, dialog)) dialog.close();
          pressedOutside = false;
        });
      }
    }

    const sweepDialog = document.getElementById("sweep-dialog");
    if (sweepDialog) {
      sweepDialog.addEventListener("close", () => {
        const chosen = sweepDialog.returnValue;
        sweepDialog.returnValue = "";
        if (chosen === "confirm") executeWorktreeSweep();
      });
    }
  }

  /* ---- Tabs ---- */
  function tabHeadingKey(tabId) {
    const map = {
      overview: "headOverview",
      timeline: "headTimeline",
      board: "headBoard",
      specs: "headSpecs",
      workspace: "headWorkspace",
      metrics: "headMetrics",
    };
    return map[tabId] || "headOverview";
  }

  function selectTab(tabId, focusTab, opts) {
    const prevTab = state.activeTab;
    hideChartTooltip();
    closeSearchResults();
    state.activeTab = tabId;
    const heading = document.getElementById("view-heading");
    if (heading) heading.textContent = tr(tabHeadingKey(tabId));

    const tabs = Array.from(document.querySelectorAll('#main-tablist [role="tab"]'));
    for (const tab of tabs) {
      const isSelected = tab.dataset.tab === tabId;
      tab.setAttribute("aria-selected", isSelected ? "true" : "false");
      tab.toggleAttribute("focusgroupstart", isSelected);
      if (!Object.hasOwn(HTMLElement.prototype, "focusGroup")) {
        tab.tabIndex = isSelected ? 0 : -1;
      }
      if (isSelected) {
        tab.scrollIntoView({ block: "nearest", inline: "nearest" });
        if (focusTab) tab.focus();
      }
    }
    const panels = Array.from(document.querySelectorAll('#panels-host [role="tabpanel"]'));
    for (const panel of panels) {
      if (panel.dataset.panel === tabId) panel.removeAttribute("hidden");
      else panel.hidden = "until-found";
    }
    if (!(opts && opts.preserveScroll) && prevTab !== tabId) {
      window.scrollTo(0, 0);
    }
    syncHashFromState();
  }

  function initTabs() {
    const tablist = document.getElementById("main-tablist");
    if (!tablist) return;
    const tabs = Array.from(tablist.querySelectorAll('[role="tab"]'));
    for (const tab of tabs) {
      tab.addEventListener("click", () => selectTab(tab.dataset.tab, false));
    }

    if (!Object.hasOwn(HTMLElement.prototype, "focusGroup")) {
      tablist.addEventListener("keydown", (e) => {
        const visibleTabs = tabs.filter((t) => !t.hidden);
        const idx = visibleTabs.indexOf(document.activeElement);
        if (idx < 0) return;
        let next = -1;
        if (e.key === "ArrowDown" || e.key === "ArrowRight") next = (idx + 1) % visibleTabs.length;
        else if (e.key === "ArrowUp" || e.key === "ArrowLeft") next = (idx - 1 + visibleTabs.length) % visibleTabs.length;
        else if (e.key === "Home") next = 0;
        else if (e.key === "End") next = visibleTabs.length - 1;
        if (next >= 0) {
          e.preventDefault();
          selectTab(visibleTabs[next].dataset.tab, true);
        }
      });
    }

    for (const panel of document.querySelectorAll('#panels-host [role="tabpanel"]')) {
      panel.addEventListener("beforematch", () => {
        if (panel.dataset.panel) selectTab(panel.dataset.panel, false, { preserveScroll: true });
      });
    }
  }

  /* ---- Live Server Safe Actions ---- */
  async function apiPost(path, body) {
    if (runtime.mode !== "live" || !runtime.token) throw new Error("Live server actions are disabled in static snapshot mode");
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Qstack-Token": runtime.token },
      body: JSON.stringify(body || {}),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  async function refreshLive(withFetch) {
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/refresh", { fetch: Boolean(withFetch) });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        state.sampleMode = false;
        snapshot = liveSnapshot;
        renderAll();
        showToast(tr("toastRefreshed"), "ok");
      }
    } catch (err) {
      showToast(tr("toastRefreshFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  async function exportStaticHtml() {
    if (runtime.mode !== "live") {
      const blob = new Blob([JSON.stringify(liveSnapshot, null, 2)], { type: "application/json;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const a = el("a", { href: url, download: `qstack-snapshot-${(liveSnapshot.project && liveSnapshot.project.title) || "project"}.json` });
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      showToast(tr("toastDownloaded"), "ok");
      return;
    }
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/export", {});
      showToast(tr("toastExported", { p: data.relativePath || data.path }), "ok");
    } catch (err) {
      showToast(tr("toastExportFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  function openSweepDialog() {
    const dialog = document.getElementById("sweep-dialog");
    const listHost = document.getElementById("sweep-dialog-list");
    if (!dialog || !listHost) return;
    const removables = ((liveSnapshot.workspace && liveSnapshot.workspace.worktrees) || []).filter((w) => w.status === "REMOVABLE");
    clearNode(listHost);
    if (!removables.length) {
      showToast(tr("toastSweepNone"), "warn");
      return;
    }
    for (const wt of removables) {
      listHost.appendChild(
        el("li", { className: "check-item" }, el("span", { className: "pill pill-ok" }, "REMOVABLE"), el("div", null, el("div", { className: "mono" }, wt.path), el("div", { className: "card-sub" }, `${tr("branch")}: ${wt.label}`)))
      );
    }
    dialog.showModal();
  }

  async function executeWorktreeSweep() {
    if (state.busy) return;
    state.busy = true;
    updateActionButtons();
    try {
      const data = await apiPost("/api/worktree/sweep", {});
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        if (!state.sampleMode) snapshot = liveSnapshot;
        renderAll();
      }
      const rem = ((data.applied && data.applied.removed) || []).length;
      const fail = ((data.applied && data.applied.failed) || []).length;
      showToast(fail > 0 ? tr("toastSweepPartial", { r: rem, f: fail }) : tr("toastSweepOk", { r: rem }), fail > 0 ? "warn" : "ok");
    } catch (err) {
      showToast(tr("toastSweepFail", { e: err.message }), "danger");
    } finally {
      state.busy = false;
      updateActionButtons();
    }
  }

  function canWriteGithubNow() {
    return Boolean(
      runtime.mode === "live" &&
      !state.sampleMode &&
      snapshot &&
      snapshot.project &&
      snapshot.project.allowGitHubWrites &&
      !snapshot.project.offline
    );
  }

  async function apiGet(path) {
    if (runtime.mode !== "live") throw new Error("Live server API unavailable in static snapshot mode");
    const res = await fetch(path, { method: "GET", headers: { Accept: "application/json" } });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  /* ---- URL Hash Deep-Linking & State Persistence ---- */
  let suppressHashSync = false;
  function syncHashFromState() {
    if (suppressHashSync) return;
    try {
      const params = new URLSearchParams();
      if (state.activeTab === "specs" && state.specTab && state.specTab !== "items") params.set("sub", state.specTab);
      if (state.activeTab === "board") {
        if (state.completionFilter !== "all") params.set("f", state.completionFilter);
        if (state.sprintFilter !== "all") params.set("sprint", state.sprintFilter);
        if (state.labelFilter !== "all") params.set("label", state.labelFilter);
        if (state.milestoneFilter !== "all") params.set("ms", state.milestoneFilter);
        if (state.boardView !== "kanban") params.set("view", state.boardView);
      }
      const qs = params.toString();
      const nextHash = `#${state.activeTab}${qs ? `?${qs}` : ""}`;
      if (window.location.hash !== nextHash) {
        window.history.replaceState(null, "", nextHash);
      }
    } catch (_e) {}
  }

  function restoreStateFromHash() {
    const raw = (window.location.hash || "").replace(/^#/, "");
    if (!raw) return;
    const [routePart, qsPart] = raw.split("?", 2);
    const params = new URLSearchParams(qsPart || "");
    const parts = routePart.split("/").filter(Boolean);
    if (!parts.length) return;

    suppressHashSync = true;
    try {
      if (parts[0] === "issue" && parts[1] && /^\d+$/.test(parts[1])) {
        const num = parseInt(parts[1], 10);
        selectTab("board", false);
        const found = (snapshot.tasks || []).find((t) => t.number === num);
        if (found) setTimeout(() => openTaskDetail(found), 0);
        return;
      }
      if (parts[0] === "spec" && parts[1]) {
        const sid = decodeURIComponent(parts[1]).toUpperCase();
        selectTab("specs", false);
        const found = ((snapshot.specs && snapshot.specs.requirements) || []).find((r) => String(r.id || "").toUpperCase() === sid);
        if (found) setTimeout(() => openSpecDetail(found), 0);
        return;
      }
      const validTabs = new Set(["overview", "timeline", "board", "specs", "workspace", "metrics"]);
      if (validTabs.has(parts[0])) {
        state.activeTab = parts[0];
        if (parts[0] === "specs") {
          const sub = parts[1] || params.get("sub");
          if (sub && ["items", "ac_queue", "triage_drift", "todos", "docs"].includes(sub)) state.specTab = sub;
        }
        if (parts[0] === "board") {
          if (params.get("f")) state.completionFilter = params.get("f");
          if (params.get("sprint")) state.sprintFilter = params.get("sprint");
          if (params.get("label")) state.labelFilter = params.get("label");
          if (params.get("ms")) state.milestoneFilter = params.get("ms");
          if (params.get("view") && ["kanban", "table", "hierarchy", "epics"].includes(params.get("view"))) state.boardView = params.get("view");
        }
        selectTab(state.activeTab, false);
        // The initial renderAll() ran before the hash was read: redraw the panels whose state the hash sets.
        if (parts[0] === "board") renderBoard();
        if (parts[0] === "specs") renderSpecs();
      }
    } finally {
      suppressHashSync = false;
    }
  }

  /* ---- Post-Interaction Form Validation ARIA Sync (modern-web-guidance: validate-input-after-interaction) ---- */
  function initFormValidationSync() {
    const supportsUserInvalid = typeof CSS !== "undefined" && CSS.supports && CSS.supports("selector(:user-invalid)");
    const dirtyState = new WeakMap();
    const flagged = new WeakSet();

    const linkError = (node, shown) => {
      const errorId = node.dataset ? node.dataset.error : "";
      if (!errorId) return;
      const ids = (node.getAttribute("aria-describedby") || "").split(/\s+/).filter((id) => id && id !== errorId);
      if (shown) ids.push(errorId);
      if (ids.length) node.setAttribute("aria-describedby", ids.join(" "));
      else node.removeAttribute("aria-describedby");
    };

    const syncAria = (node) => {
      if (!node || !node.matches || !node.matches("input, select, textarea")) return;
      const invalid = supportsUserInvalid
        ? node.matches(":user-invalid")
        : node.classList.contains("user-invalid-fallback");
      if (invalid) {
        node.setAttribute("aria-invalid", "true");
        linkError(node, true);
        flagged.add(node);
      } else if (flagged.has(node) || node.getAttribute("aria-invalid") !== "true") {
        node.setAttribute("aria-invalid", "false");
        linkError(node, false);
        flagged.delete(node);
      }
    };

    const updateFallback = (node) => {
      if (!node || !node.validity) return;
      const ok = node.validity.valid;
      node.classList.toggle("user-invalid-fallback", !ok);
      syncAria(node);
    };

    document.addEventListener("blur", (e) => {
      if (!e.target || !e.target.matches || !e.target.matches("input, select, textarea")) return;
      if (!supportsUserInvalid) {
        const st = dirtyState.get(e.target) || { interacted: false, blurred: false };
        st.blurred = true;
        dirtyState.set(e.target, st);
        if (st.interacted) updateFallback(e.target);
      } else {
        syncAria(e.target);
      }
    }, true);

    document.addEventListener("input", (e) => {
      if (!e.target || !e.target.matches || !e.target.matches("input, select, textarea")) return;
      if (!supportsUserInvalid) {
        const st = dirtyState.get(e.target) || { interacted: false, blurred: false };
        st.interacted = true;
        dirtyState.set(e.target, st);
        if (st.blurred) updateFallback(e.target);
      } else if (e.target.hasAttribute("aria-invalid")) {
        syncAria(e.target);
      }
    });

    document.addEventListener("invalid", (e) => {
      if (!e.target || !e.target.matches || !e.target.matches("input, select, textarea")) return;
      if (!supportsUserInvalid) {
        dirtyState.set(e.target, { interacted: true, blurred: true });
        updateFallback(e.target);
      } else {
        syncAria(e.target);
      }
    }, true);
  }

  async function refreshSingleIssueAction(issueNum, onUpdated) {
    if (runtime.mode !== "live" || state.sampleMode) return null;
    try {
      const data = await apiPost("/api/refresh/issue", { number: issueNum });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr("toastIssueSynced", { n: issueNum }), "ok");
      if (typeof onUpdated === "function") onUpdated(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      return null;
    }
  }

  async function toggleGithubCheckbox(task, lineNo, expectedText, nextChecked, onSuccess) {
    if (!canWriteGithubNow()) {
      showToast(tr("githubWriteDisabledHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/github/checkbox/toggle", {
        number: task.number,
        line: lineNo,
        expectedText,
        checked: Boolean(nextChecked),
        expectedUpdatedAt: task.updatedAt || null,
      });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr("toastGhCbUpdated", { n: task.number }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      renderAll();
      return null;
    }
  }

  async function updateGithubBoard(issueNum, fieldsPayload, onSuccess) {
    if (!canWriteGithubNow()) {
      showToast(tr("githubWriteDisabledHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/github/board/update", { number: issueNum, ...fieldsPayload });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr("toastBoardUpdated", { n: issueNum }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      return null;
    }
  }

  async function postGithubTaskNote(issueNum, message, isMilestone, onSuccess) {
    if (!canWriteGithubNow()) {
      showToast(tr("githubWriteDisabledHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/github/task/note", { number: issueNum, message, milestone: Boolean(isMilestone) });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr("toastNotePosted", { n: issueNum }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      return null;
    }
  }

  async function updateGithubLabels(issueNum, add, remove, onSuccess) {
    if (!canWriteGithubNow()) {
      showToast(tr("githubWriteDisabledHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/github/issue/labels", { number: issueNum, add: add || [], remove: remove || [] });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr("toastLabelsUpdated", { n: issueNum }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      return null;
    }
  }

  async function createGithubIssueAction(payload, onSuccess) {
    if (!canWriteGithubNow()) {
      showToast(tr("githubWriteDisabledHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/github/issue/create", payload);
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      const num = data.created && data.created.number ? data.created.number : "";
      showToast(tr("toastIssueCreated", { n: num || "new" }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
      return data;
    } catch (err) {
      showToast(tr("toastGhActionFail", { e: err.message }), "danger");
      return null;
    }
  }

  function openTaskByNumber(num) {
    const found = (snapshot.tasks || []).find((x) => x.number === num);
    if (found) { openTaskDetail(found); return true; }
    return false;
  }

  function openSpecByIdOrPath(idOrPath) {
    const list = (snapshot.specs && snapshot.specs.requirements) || [];
    const upper = String(idOrPath || "").toUpperCase();
    const found = list.find((r) => r.path === idOrPath || String(r.id || "").toUpperCase() === upper);
    if (found) { openSpecDetail(found); return true; }
    return false;
  }

  async function openDocDetail(relPath, titleText) {
    const contentHost = el("div", { className: "card-sub" }, tr("loadingDoc"));
    openInspector(titleText || relPath, el("div", { className: "card-sub mono" }, relPath), [contentHost], []);
    if (runtime.mode !== "live" || state.sampleMode) {
      contentHost.textContent = tr("todoStaticHint");
      return;
    }
    try {
      const data = await apiGet(`/api/doc?path=${encodeURIComponent(relPath)}`);
      clearNode(contentHost);
      contentHost.className = "";
      contentHost.appendChild(el("pre", { className: "doc-preview-pre" }, (data.doc && data.doc.content) || ""));
    } catch (err) {
      contentHost.textContent = err.message;
    }
  }

  function openCreateIssueDrawer(prefill) {
    const pf = prefill || {};
    const titleInp = el("input", {
      type: "text",
      id: "new-issue-title",
      className: "todo-input",
      value: pf.title || "",
      placeholder: tr("issueTitlePlaceholder"),
      required: true,
      maxlength: "240",
      "aria-invalid": "false",
      "data-error": "new-issue-title-err",
      autofocus: true,
    });
    const bodyTa = el("textarea", {
      id: "new-issue-body",
      className: "field-textarea",
      placeholder: tr("issueBodyPlaceholder"),
    }, pf.body || "");
    const labelsInp = el("input", {
      type: "text",
      id: "new-issue-labels",
      className: "todo-input",
      value: (pf.labels || []).join(", "),
      placeholder: tr("issueLabelsPlaceholder"),
    });
    const form = el(
      "form",
      {
        className: "stack",
        onSubmit: async (e) => {
          e.preventDefault();
          if (!titleInp.reportValidity()) return;
          const labels = (labelsInp.value || "").split(",").map((s) => s.trim()).filter(Boolean);
          const res = await createGithubIssueAction({
            title: titleInp.value.trim(),
            body: bodyTa.value || "",
            labels,
            todoId: pf.todoId || "",
          });
          if (res && res.ok) {
            const dlg = document.getElementById("detail-dialog");
            if (dlg && dlg.open) dlg.close();
            if (res.created && res.created.number) openTaskByNumber(res.created.number);
          }
        },
      },
      el(
        "div",
        { className: "field-stack" },
        el("label", { className: "field-label", for: "new-issue-title" }, tr("issueTitleLabel")),
        titleInp,
        el("div", { id: "new-issue-title-err", className: "error-msg" }, tr("issueTitleError"))
      ),
      el(
        "div",
        { className: "field-stack" },
        el("label", { className: "field-label", for: "new-issue-body" }, tr("issueBodyLabel")),
        bodyTa
      ),
      el(
        "div",
        { className: "field-stack" },
        el("label", { className: "field-label", for: "new-issue-labels" }, tr("issueLabelsLabel")),
        labelsInp
      ),
      el("div", { className: "row-between" }, el("span", null), el("button", { type: "submit", className: "btn btn-primary" }, tr("createIssueBtn")))
    );
    openInspector(tr("createIssueTitle"), null, [form], []);
  }

  async function toggleLocalCheckbox(relPath, lineNo, expectedText, nextChecked, onSuccess) {
    if (runtime.mode !== "live" || state.sampleMode) {
      showToast(tr("todoStaticHint"), "warn");
      return;
    }
    try {
      const data = await apiPost("/api/checkbox/toggle", {
        path: relPath,
        line: lineNo,
        expectedText,
        checked: Boolean(nextChecked),
      });
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      showToast(tr(nextChecked ? "toastCbChecked" : "toastCbUnchecked", { p: relPath }), "ok");
      if (typeof onSuccess === "function") onSuccess(data);
    } catch (err) {
      showToast(tr("toastCbFail", { e: err.message }), "danger");
      renderAll();
    }
  }

  async function mutateLocalTodoAction(payload, toastKey) {
    if (runtime.mode !== "live" || state.sampleMode) {
      showToast(tr("todoStaticHint"), "warn");
      return null;
    }
    try {
      const data = await apiPost("/api/todos", payload);
      if (data.snapshot) {
        liveSnapshot = data.snapshot;
        snapshot = liveSnapshot;
        renderAll();
      }
      if (toastKey) showToast(tr(toastKey), "ok");
      return data;
    } catch (err) {
      showToast(tr("toastTodoFail", { e: err.message }), "danger");
      return null;
    }
  }

  function jumpToAddTodo(refId) {
    const dlg = document.getElementById("detail-dialog");
    if (dlg && dlg.open) dlg.close();
    state.specTab = "todos";
    state.todoDraftRef = refId || "";
    selectTab("specs", false);
    renderSpecs();
    setTimeout(() => {
      const inp = document.getElementById("todo-text-input");
      if (inp) inp.focus();
    }, 30);
  }

  function jumpToRequirementsFilter(statusFilter, subTab) {
    state.specTab = subTab || "items";
    if (statusFilter) state.specFilter = statusFilter;
    selectTab("specs", false);
    renderSpecs();
  }

  /* ---- Right-Side Inspector Drawer ---- */
  function openInspector(titleText, subtitleNode, bodyNodes, footerNodes) {
    hideChartTooltip();
    const dialog = document.getElementById("detail-dialog");
    const titleEl = document.getElementById("detail-title");
    const subEl = document.getElementById("detail-subtitle");
    const bodyEl = document.getElementById("detail-body");
    const footEl = document.getElementById("detail-foot");
    if (!dialog) return;
    titleEl.textContent = titleText;
    clearNode(subEl);
    if (subtitleNode) subEl.appendChild(subtitleNode);
    clearNode(bodyEl);
    for (const n of bodyNodes || []) if (n) bodyEl.appendChild(n);
    clearNode(footEl);
    for (const n of footerNodes || []) if (n) footEl.appendChild(n);
    footEl.appendChild(el("form", { method: "dialog" }, el("button", { type: "submit", className: "btn" }, tr("close"))));
    dialog.showModal();
    if (titleEl && typeof titleEl.focus === "function") titleEl.focus({ preventScroll: true });
  }

  function openWarningsInspector() {
    const warns = snapshot.warnings || [];
    openInspector(
      tr("noticesTitle", { n: warns.length }),
      el("div", { className: "card-sub", style: { marginBlockStart: "0.25rem" } }, tr("noticesSub")),
      [
        warns.length
          ? el("ul", { className: "checklist" }, warns.map((w) => el("li", { className: "check-item" }, el("span", { className: "pill pill-warn" }, "WARN"), el("span", null, w))))
          : el("div", { className: "empty-state" }, tr("noticesHealthy")),
      ],
      []
    );
  }

  function openTaskDetail(task) {
    const canEditLocal = runtime.mode === "live" && !state.sampleMode;
    const canWriteGh = canWriteGithubNow();
    const p = snapshot.project || {};
    const boardMeta = p.board || {};
    const statusOpts = (boardMeta.statusOptions && boardMeta.statusOptions.length) ? boardMeta.statusOptions : (p.statusOrder || ["In Progress", "Todo", "Done"]);
    const sprintOpts = (snapshot.filters && snapshot.filters.sprints) || [];

    const statusPills = [
      pillForStatus(task.boardStatus, task.completed),
      task.verifyPending ? el("span", { className: "pill pill-warn" }, tr("specsVerifyPending")) : null,
      task.isBlocked ? el("span", { className: "pill pill-danger" }, tr("wfBlockedTag")) : null,
      task.isFrontier ? el("span", { className: "pill pill-ok" }, tr("wfFrontierTag")) : null,
      task.needsHuman ? el("span", { className: "pill pill-warn" }, tr("triageBtnHuman")) : null,
    ];

    const schedText = task.projectStartDate || task.projectTargetDate
      ? `${task.projectStartDate || "…"} → ${task.projectTargetDate || "…"}`
      : (task.iterationWindow && task.iterationWindow.startDate ? `${task.iterationWindow.title || ""} (${task.iterationWindow.startDate})` : null);

    const props = el(
      "div",
      { className: "prop-grid" },
      el("span", { className: "prop-key" }, tr("propStatus")),
      el("div", { className: "task-card-meta" }, ...statusPills),
      el("span", { className: "prop-key" }, tr("propCycle")),
      el("div", null, task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : el("span", { className: "card-sub" }, tr("unassigned"))),
      task.milestone ? el("span", { className: "prop-key" }, tr("propMilestone")) : null,
      task.milestone ? el("div", null, el("span", { className: "pill pill-violet" }, `${task.milestone.title}${task.milestone.dueOn ? ` · ${String(task.milestone.dueOn).slice(0, 10)}` : ""}`)) : null,
      task.priority ? el("span", { className: "prop-key" }, tr("propPriority")) : null,
      task.priority ? el("div", null, el("span", { className: "pill" }, task.priority)) : null,
      schedText ? el("span", { className: "prop-key" }, tr("propSchedule")) : null,
      schedText ? el("div", { className: "mono num" }, schedText) : null,
      task.projectEstimate !== null && task.projectEstimate !== undefined ? el("span", { className: "prop-key" }, tr("propEstimate")) : null,
      task.projectEstimate !== null && task.projectEstimate !== undefined ? el("div", { className: "mono num" }, String(task.projectEstimate)) : null,
      el("span", { className: "prop-key" }, tr("propAssignee")),
      el("div", { className: "task-card-meta" }, (task.assignees || []).length ? task.assignees.map((a) => el("span", { className: "pill" }, `@${a}`)) : el("span", { className: "card-sub" }, tr("unassigned"))),
      el("span", { className: "prop-key" }, tr("propProgress")),
      el("div", { className: "mono num" }, `${task.progressPct}% · ${progressSourceLabel(task.progressSource)}`),
      el("span", { className: "prop-key" }, tr("propTier")),
      el("div", null, el("span", { className: "pill" }, task.tier))
    );

    const sections = [
      props,
      barRow(tr("completion"), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill", true),
    ];

    // Guarded GitHub Board & Label controls when `dashboard.allowGitHubWrites: true`.
    if (canWriteGh) {
      const statusSel = el(
        "select",
        {
          className: "select",
          "aria-label": tr("propStatus"),
          onChange: (e) => {
            if (!e.target.value) return;
            updateGithubBoard(task.number, { status: e.target.value }, () => openTaskByNumber(task.number));
          },
        },
        statusOpts.map((opt) => el("option", { value: opt, selected: opt === task.boardStatus }, opt))
      );
      const controls = [];
      if (p.boardEnabled) {
        controls.push(statusSel);
        if (boardMeta.sprintField && sprintOpts.length) {
          const spSel = el(
            "select",
            {
              className: "select",
              "aria-label": tr("propCycle"),
              onChange: (e) => {
                updateGithubBoard(task.number, { sprint: e.target.value }, () => openTaskByNumber(task.number));
              },
            },
            el("option", { value: "", selected: !task.sprint }, tr("noCycle")),
            ...sprintOpts.map((sp) => el("option", { value: sp, selected: sp === task.sprint }, sp))
          );
          controls.push(spSel);
        }
      }
      const hasVerify = Boolean(task.hasVerifyLabel);
      controls.push(
        el(
          "button",
          {
            type: "button",
            className: "btn btn-sm",
            onClick: () => updateGithubLabels(task.number, hasVerify ? [] : ["verify-later"], hasVerify ? ["verify-later"] : [], () => openTaskByNumber(task.number)),
          },
          tr("triageBtnVerify")
        )
      );
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("boardControlTitle")),
          el("div", { className: "drawer-actions-bar" }, ...controls)
        )
      );
    }

    // Parent / Sub-issues / Blocking Edges.
    const hasRelations = Boolean(task.parent || (task.subIssuesList && task.subIssuesList.length) || (task.blockedBy && task.blockedBy.length) || (task.blocking && task.blocking.length));
    if (hasRelations) {
      const relNodes = [];
      if (task.parent) {
        relNodes.push(
          el(
            "div",
            { className: "check-item row-between" },
            el("span", { className: "pill pill-violet" }, tr("propParent")),
            el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => openTaskByNumber(task.parent.number) }, `#${task.parent.number} ${task.parent.title}`),
            el("span", { className: task.parent.state === "CLOSED" ? "pill pill-ok" : "pill" }, task.parent.state)
          )
        );
      }
      if (task.blockedBy && task.blockedBy.length) {
        relNodes.push(el("div", { className: "detail-section-title", style: { marginBlockStart: "0.3rem" } }, tr("blockedBySec", { n: task.blockedBy.length })));
        for (const b of task.blockedBy) {
          const isOpen = String(b.state || "OPEN").toUpperCase() !== "CLOSED";
          relNodes.push(
            el(
              "div",
              { className: "check-item row-between" },
              el("span", { className: isOpen ? "pill pill-danger" : "pill pill-ok" }, isOpen ? "BLOCKING" : "RESOLVED"),
              el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => openTaskByNumber(b.number) }, `#${b.number} ${b.title}`),
              el("span", { className: "mono card-sub" }, b.state)
            )
          );
        }
      }
      if (task.subIssuesList && task.subIssuesList.length) {
        relNodes.push(el("div", { className: "detail-section-title", style: { marginBlockStart: "0.3rem" } }, tr("subIssuesSec", { c: task.subIssues.completed, t: task.subIssues.total })));
        for (const sub of task.subIssuesList) {
          const done = String(sub.state || "").toUpperCase() === "CLOSED";
          relNodes.push(
            el(
              "div",
              { className: "check-item row-between" },
              el("span", { className: done ? "pill pill-ok" : "pill" }, done ? "CLOSED" : "OPEN"),
              el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => openTaskByNumber(sub.number) }, `#${sub.number} ${sub.title}`)
            )
          );
        }
      }
      if (task.blocking && task.blocking.length) {
        relNodes.push(el("div", { className: "detail-section-title", style: { marginBlockStart: "0.3rem" } }, tr("blockingSec", { n: task.blocking.length })));
        for (const bl of task.blocking) {
          relNodes.push(
            el(
              "div",
              { className: "check-item row-between" },
              el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => openTaskByNumber(bl.number) }, `#${bl.number} ${bl.title}`),
              el("span", { className: "mono card-sub" }, bl.state)
            )
          );
        }
      }
      sections.push(el("div", { className: "stack" }, ...relNodes));
    }

    if (task.linkedPrs && task.linkedPrs.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("linkedPrs")),
          el(
            "div",
            { className: "stack" },
            task.linkedPrs.map((pr) =>
              el(
                "div",
                { className: "check-item row-between" },
                el("div", null, safeLink(`PR #${pr.number} ${pr.title}`, pr.url), el("div", { className: "card-sub mono" }, pr.headRefName)),
                el(
                  "div",
                  { className: "task-card-meta" },
                  el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, pr.isDraft ? "DRAFT" : pr.state),
                  String(pr.mergeable || "").toUpperCase() === "CONFLICTING" ? el("span", { className: "pill pill-danger" }, tr("prConflictBadge")) : null,
                  pillForPrChecks(pr.checks)
                )
              )
            )
          )
        )
      );
    }

    if (task.acceptanceCriteria && task.acceptanceCriteria.total > 0) {
      const inheritedSpecPath = task.acInheritedFromSpec && task.reqDoc ? task.reqDoc.path : null;
      const acVerif = task.acVerification || {};
      const verifPill =
        acVerif.status === "evidenced"
          ? el("span", { className: "pill pill-ok" }, tr("acVerifEvidenced"))
          : acVerif.status === "declared"
            ? el("span", { className: "pill pill-warn" }, tr("acVerifDeclared"))
            : null;
      sections.push(
        el(
          "div",
          null,
          el(
            "div",
            { className: "task-card-meta", style: { marginBottom: "6px", justifyContent: "space-between" } },
            el("h2", { className: "detail-section-title", style: { margin: 0 } }, tr("acSection", { c: task.acceptanceCriteria.completed, t: task.acceptanceCriteria.total })),
            verifPill
          ),
          el(
            "ul",
            { className: "checklist" },
            task.acceptanceCriteria.items.map((it) => {
              if (inheritedSpecPath && canEditLocal && it.line) {
                return el(
                  "li",
                  null,
                  el(
                    "label",
                    { className: "check-item ac-check-row-interactive" },
                    el("input", {
                      type: "checkbox",
                      className: "ac-native-cb",
                      checked: Boolean(it.checked),
                      onChange: (e) => toggleLocalCheckbox(inheritedSpecPath, it.line, it.text, Boolean(e.target.checked), () => openTaskByNumber(task.number)),
                    }),
                    el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                  )
                );
              }
              if (!inheritedSpecPath && canWriteGh && it.line) {
                return el(
                  "li",
                  null,
                  el(
                    "label",
                    { className: "check-item ac-check-row-interactive" },
                    el("input", {
                      type: "checkbox",
                      className: "ac-native-cb",
                      checked: Boolean(it.checked),
                      onChange: (e) => toggleGithubCheckbox(task, it.line, it.text, Boolean(e.target.checked), () => openTaskByNumber(task.number)),
                    }),
                    el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                  )
                );
              }
              return el("li", { className: "check-item" }, el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""), el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text));
            })
          )
        )
      );
    }

    if (task.acceptanceCriteria && task.acceptanceCriteria.headings && task.acceptanceCriteria.headings.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("specAcHeadingsSec", { n: task.acceptanceCriteria.headingsCount || task.acceptanceCriteria.headings.length })),
          el(
            "ul",
            { className: "checklist" },
            task.acceptanceCriteria.headings.map((hd) =>
              el("li", { className: "check-item" }, el("span", { className: "pill pill-violet mono" }, hd.id), el("span", null, hd.title))
            )
          )
        )
      );
    }

    if (task.acEvidenceRefs && task.acEvidenceRefs.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("acEvidenceSec", { n: task.acEvidenceRefs.length })),
          el("div", { className: "task-card-meta" }, task.acEvidenceRefs.map((ref) => el("span", { className: "pill pill-ok mono" }, ref)))
        )
      );
    }

    // Issue Spec / Body Preview Accordion (`<details>` without heading inside `<summary>`).
    if (task.bodySummary && task.bodySummary.hasBody) {
      const bodyNodes = [];
      if (task.bodySummary.sections && task.bodySummary.sections.length) {
        for (const sec of task.bodySummary.sections) {
          bodyNodes.push(el("div", { className: "detail-section-title", style: { marginBlockStart: "0.45rem" } }, sec.heading));
          bodyNodes.push(renderFormattedNote(sec.text));
        }
      } else if (task.bodySummary.preview) {
        bodyNodes.push(el("pre", { className: "doc-preview-pre" }, task.bodySummary.preview));
      }
      sections.push(
        el(
          "details",
          { className: "q-disclosure" },
          el("summary", null, tr("bodyPreviewSec")),
          el("div", { className: "stack", style: { marginBlockStart: "0.4rem" } }, ...bodyNodes)
        )
      );
    }

    if (task.latestStatusNote) {
      sections.push(
        el("div", null, el("h2", { className: "detail-section-title" }, tr("latestNote", { a: task.latestStatusNote.author, t: formatTime(task.latestStatusNote.updatedAt) })), renderFormattedNote(task.latestStatusNote.body))
      );
    }

    if (task.milestones && task.milestones.length) {
      sections.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("milestonesSec", { n: task.milestones.length })),
          el("div", { className: "stack" }, task.milestones.map((m) => el("div", { className: "stack", style: { gap: "0.2rem" } }, el("div", { className: "card-sub" }, `@${m.author} · ${formatTime(m.updatedAt)}`), renderFormattedNote(m.body))))
        )
      );
    }

    // Inline Task Note / Milestone Composer when `allowGitHubWrites` is enabled.
    if (canWriteGh) {
      const noteTa = el("textarea", {
        id: `task-note-ta-${task.number}`,
        className: "field-textarea",
        placeholder: tr("notePlaceholder"),
        required: true,
        "aria-invalid": "false",
        "data-error": `task-note-err-${task.number}`,
      });
      const msCb = el("input", { type: "checkbox", className: "ac-native-cb" });
      const noteForm = el(
        "form",
        {
          className: "stack",
          style: { marginBlockStart: "0.5rem" },
          onSubmit: async (e) => {
            e.preventDefault();
            if (!noteTa.reportValidity()) return;
            const txt = (noteTa.value || "").trim();
            if (!txt) return;
            await postGithubTaskNote(task.number, txt, Boolean(msCb.checked), () => openTaskByNumber(task.number));
          },
        },
        el(
          "div",
          { className: "field-stack" },
          noteTa,
          el("div", { id: `task-note-err-${task.number}`, className: "error-msg" }, tr("noteErrorEmpty"))
        ),
        el(
          "div",
          { className: "row-between" },
          el("label", { className: "legend-item", style: { cursor: "pointer" } }, msCb, el("span", null, tr("noteMilestoneLabel"))),
          el("button", { type: "submit", className: "btn btn-sm btn-primary" }, tr("postNoteBtn"))
        )
      );
      sections.push(el("details", { className: "q-disclosure" }, el("summary", null, tr("postNoteTitle")), noteForm));
    }

    if (task.worktree || task.workFolder || task.reqDoc) {
      const localItems = [];
      if (task.worktree) localItems.push(el("div", { className: "check-item" }, pillForWorktreeStatus(task.worktree.status), el("span", { className: "mono" }, task.worktree.branch)));
      if (task.reqDoc) {
        localItems.push(
          el(
            "div",
            { className: "check-item row-between" },
            el("div", { className: "task-card-meta" }, el("span", { className: "pill pill-violet" }, task.reqDoc.id), el("span", { className: "mono" }, task.reqDoc.path)),
            el("button", { type: "button", className: "btn btn-sm", onClick: () => openSpecByIdOrPath(task.reqDoc.path) }, tr("inspectSpecBtn", { id: task.reqDoc.id }))
          )
        );
      }
      if (task.workFolder) localItems.push(el("div", { className: "check-item" }, el("span", { className: "pill" }, task.workFolder.archived ? tr("archived") : tr("workDir")), el("span", { className: "mono" }, `${task.workFolder.path} (${task.workFolder.fileCount} files)`)));
      sections.push(el("div", null, el("h2", { className: "detail-section-title" }, tr("localCtx")), el("div", { className: "stack" }, localItems)));
    }

    const startCmd = `qstack task start ${task.number}`;
    const statusCmd = `qstack task status --issue ${task.number}`;
    sections.push(
      el(
        "div",
        null,
        el("h2", { className: "detail-section-title" }, tr("quickCli")),
        el(
          "div",
          { className: "stack" },
          el("div", { className: "cmd-row" }, el("code", null, startCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(startCmd, "CLI") }, tr("copy"))),
          el("div", { className: "cmd-row" }, el("code", null, statusCmd), el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(statusCmd, "CLI") }, tr("copy")))
        )
      )
    );

    const footer = [];
    if (canEditLocal && !p.offline) {
      footer.push(el("button", { type: "button", className: "btn btn-sm", onClick: () => refreshSingleIssueAction(task.number, () => openTaskByNumber(task.number)) }, tr("refreshIssueBtn", { n: task.number })));
    }
    if (canEditLocal) {
      footer.push(el("button", { type: "button", className: "btn", onClick: () => jumpToAddTodo(`#${task.number}`) }, tr("addLocalTodoBtn")));
    }
    if (safeHref(task.url)) {
      footer.push(el("a", { href: safeHref(task.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, tr("openGithub")));
    }
    openInspector(`#${task.number} ${task.title}`, el("div", { className: "card-sub mono", style: { marginBlockStart: "0.2rem" } }, `${tr("updated")} ${formatTime(task.updatedAt)}`), sections, footer);
  }

  function pillForSpecStatus(req) {
    if (req.status === "completed") return el("span", { className: "pill pill-ok" }, tr("specsDone"));
    if (req.status === "verify_pending") return el("span", { className: "pill pill-warn" }, tr("specsVerifyPending"));
    if (req.status === "in_progress") return el("span", { className: "pill pill-info" }, tr("inProgress"));
    if (req.status === "archived") return el("span", { className: "pill pill-muted" }, req.archiveReason || tr("specsArchived"));
    return el("span", { className: "pill" }, tr("planned"));
  }

  function openSpecDetail(req) {
    const canEditLocal = runtime.mode === "live" && !state.sampleMode;
    const props = el(
      "div",
      { className: "prop-grid" },
      el("span", { className: "prop-key" }, tr("propId")),
      el("div", { className: "task-card-meta" }, el("span", { className: "pill pill-violet" }, req.id), req.priority ? el("span", { className: "pill" }, req.priority) : null),
      el("span", { className: "prop-key" }, tr("propStatus")),
      el("div", { className: "task-card-meta" }, pillForSpecStatus(req), req.release ? el("span", { className: "pill mono" }, req.release) : null),
      req.computedState ? el("span", { className: "prop-key" }, tr("propDelivery")) : null,
      req.computedState ? el("div", null, req.computedState) : null,
      el("span", { className: "prop-key" }, tr("propLength")),
      el("div", { className: "task-card-meta mono num" }, tr("linesUnit", { n: req.lines, m: req.maxLines }), req.overMaxLines ? el("span", { className: "pill pill-danger" }, tr("overLimitWarn", { n: req.lines, m: req.maxLines })) : null),
      el("span", { className: "prop-key" }, tr("propFile")),
      el("div", { className: "mono", style: { overflowWrap: "anywhere" } }, req.path)
    );
    const body = [props];
    if (req.design) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("linkedDesign")),
          el(
            "div",
            { className: "check-item row-between" },
            el("div", { className: "task-card-meta" }, el("span", { className: req.design.exists ? "pill pill-ok" : "pill pill-danger" }, req.design.exists ? tr("linked") : tr("missing")), req.designOverMaxLines ? el("span", { className: "pill pill-warn" }, "Over limit") : null, el("span", { className: "mono" }, req.design.path)),
            canEditLocal && req.design.exists && !req.design.external
              ? el("button", { type: "button", className: "btn btn-sm", onClick: () => openDocDetail(req.design.path, req.design.path) }, tr("loadDocBtn"))
              : null
          )
        )
      );
    }
    const allLinkedIssues = (req.linkedIssues && req.linkedIssues.length) ? req.linkedIssues : (req.linkedIssue ? [req.linkedIssue] : []);
    if (allLinkedIssues.length) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("colIssue")),
          el(
            "div",
            { className: "stack" },
            allLinkedIssues.map((li) =>
              el(
                "div",
                { className: "check-item row-between" },
                el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => openTaskByNumber(li.number) }, `#${li.number} ${li.title || ""}`),
                el("div", { className: "task-card-meta" }, pillForStatus(li.boardStatus, li.state === "CLOSED"), safeHref(li.url) ? el("a", { href: safeHref(li.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm" }, "GitHub") : null)
              )
            )
          )
        )
      );
    }
    if (req.pendingFollowups && req.pendingFollowups.length) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("pendingFollowupsSec", { n: req.pendingFollowups.length })),
          el(
            "div",
            { className: "stack" },
            req.pendingFollowups.map((fu) =>
              el(
                "div",
                { className: "check-item row-between" },
                el("button", { type: "button", className: "inline-link-btn", style: { flex: "1" }, onClick: () => { if (!openTaskByNumber(fu.number) && safeHref(fu.url)) window.open(safeHref(fu.url), "_blank", "noopener"); } }, `#${fu.number} ${fu.title}`),
                el(
                  "div",
                  { className: "task-card-meta" },
                  fu.verifyPending ? el("span", { className: "pill pill-warn" }, tr("specsVerifyPending")) : null,
                  fu.pendingAcCount > 0 ? el("span", { className: "pill num" }, tr("acLeft", { n: fu.pendingAcCount })) : null
                )
              )
            )
          )
        )
      );
    }
    if (req.acceptanceCriteria && req.acceptanceCriteria.total > 0) {
      const rAcVerif = req.acVerification || {};
      const rVerifPill =
        rAcVerif.status === "evidenced"
          ? el("span", { className: "pill pill-ok" }, tr("acVerifEvidenced"))
          : rAcVerif.status === "declared"
            ? el("span", { className: "pill pill-warn" }, tr("acVerifDeclared"))
            : null;
      body.push(
        el(
          "div",
          null,
          el(
            "div",
            { className: "task-card-meta", style: { marginBottom: "6px", justifyContent: "space-between" } },
            el("h2", { className: "detail-section-title", style: { margin: 0 } }, tr("specAcSec", { c: req.acceptanceCriteria.completed, t: req.acceptanceCriteria.total })),
            rVerifPill
          ),
          el(
            "ul",
            { className: "checklist" },
            req.acceptanceCriteria.items.map((it) => {
              if (canEditLocal && it.line) {
                return el(
                  "li",
                  null,
                  el(
                    "label",
                    { className: "check-item ac-check-row-interactive" },
                    el("input", {
                      type: "checkbox",
                      className: "ac-native-cb",
                      checked: Boolean(it.checked),
                      onChange: (e) => {
                        const checkedNow = Boolean(e.target.checked);
                        toggleLocalCheckbox(req.path, it.line, it.text, checkedNow, () => {
                          const refreshed = ((snapshot.specs && snapshot.specs.requirements) || []).find((x) => x.path === req.path);
                          if (refreshed) openSpecDetail(refreshed);
                        });
                      },
                    }),
                    el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                  )
                );
              }
              return el("li", { className: "check-item" }, el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""), el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text));
            })
          )
        )
      );
    }
    if (req.acceptanceCriteria && req.acceptanceCriteria.headings && req.acceptanceCriteria.headings.length) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("specAcHeadingsSec", { n: req.acceptanceCriteria.headingsCount || req.acceptanceCriteria.headings.length })),
          el(
            "ul",
            { className: "checklist" },
            req.acceptanceCriteria.headings.map((hd) =>
              el("li", { className: "check-item" }, el("span", { className: "pill pill-violet mono" }, hd.id), el("span", null, hd.title))
            )
          )
        )
      );
    }
    if (req.acEvidenceRefs && req.acEvidenceRefs.length) {
      body.push(
        el(
          "div",
          null,
          el("h2", { className: "detail-section-title" }, tr("acEvidenceSec", { n: req.acEvidenceRefs.length })),
          el("div", { className: "task-card-meta" }, req.acEvidenceRefs.map((ref) => el("span", { className: "pill pill-ok mono" }, ref)))
        )
      );
    }
    // On-demand local spec Markdown preview accordion (`<details>`).
    if (canEditLocal && req.path) {
      const preHost = el("div", { className: "card-sub", style: { marginBlockStart: "0.45rem" } }, tr("loadingDoc"));
      let loaded = false;
      const det = el(
        "details",
        {
          className: "q-disclosure",
          onToggle: async (e) => {
            if (!e.target.open || loaded) return;
            loaded = true;
            try {
              const data = await apiGet(`/api/doc?path=${encodeURIComponent(req.path)}`);
              clearNode(preHost);
              preHost.className = "";
              preHost.appendChild(el("pre", { className: "doc-preview-pre" }, (data.doc && data.doc.content) || ""));
            } catch (err) {
              preHost.textContent = err.message;
            }
          },
        },
        el("summary", null, tr("docPreviewSec")),
        preHost
      );
      body.push(det);
    }
    const foot = [];
    if (canEditLocal) {
      foot.push(el("button", { type: "button", className: "btn", onClick: () => jumpToAddTodo(req.id) }, tr("addLocalTodoBtn")));
    }
    if (req.linkedIssue) {
      foot.push(el("button", { type: "button", className: "btn", onClick: () => openTaskByNumber(req.linkedIssue.number) }, tr("inspectIssueBtn", { n: req.linkedIssue.number })));
      if (safeHref(req.linkedIssue.url)) {
        foot.push(el("a", { href: safeHref(req.linkedIssue.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-primary" }, tr("openIssue", { n: req.linkedIssue.number })));
      }
    }
    openInspector(req.title, null, body, foot);
  }

  /* =====================================================================
     PROJECT MANAGEMENT CHARTS
     ===================================================================== */

  function buildSparkline(values, colorVar) {
    if (!values || values.length < 2) return null;
    const w = 68;
    const h = 24;
    const maxV = Math.max(1, ...values);
    const step = w / Math.max(1, values.length - 1);
    const pts = values.map((v, i) => ({ x: i * step, y: h - 3 - ((v / maxV) * (h - 6)) }));
    const lineD = smoothPath(pts);
    const areaD = `${lineD} L${w},${h} L0,${h} Z`;
    const gid = nextId("spk");
    return svgEl(
      "svg",
      { width: String(w), height: String(h), viewBox: `0 0 ${w} ${h}`, "aria-hidden": "true" },
      svgEl("defs", null, svgEl("linearGradient", { id: gid, x1: "0", y1: "0", x2: "0", y2: "1" }, svgEl("stop", { offset: "0%", "stop-color": colorVar, "stop-opacity": "0.24" }), svgEl("stop", { offset: "100%", "stop-color": colorVar, "stop-opacity": "0" }))),
      svgEl("path", { d: areaD, fill: `url(#${gid})` }),
      svgEl("path", { d: lineD, fill: "none", stroke: colorVar, "stroke-width": "1.75", "stroke-linecap": "round" })
    );
  }

  function buildMultiRingGauge(rings, centerPct, centerLabel) {
    const size = 146;
    const cx = size / 2;
    const cy = size / 2;
    const radii = [61, 48, 35];
    const strokeW = 8.5;
    const nodes = [];

    rings.forEach((ring, idx) => {
      const r = radii[idx] || 35;
      const circ = 2 * Math.PI * r;
      const val = ring.pct === null || ring.pct === undefined ? 0 : Math.max(0, Math.min(100, ring.pct));
      const offset = circ * (1 - val / 100);
      nodes.push(svgEl("circle", { cx: String(cx), cy: String(cy), r: String(r), fill: "none", stroke: "var(--surface-subtle)", "stroke-width": String(strokeW) }));
      const arc = svgEl("circle", {
        class: "chart-hover-target",
        cx: String(cx), cy: String(cy), r: String(r),
        fill: "none",
        stroke: toneColor(ring.tone),
        "stroke-width": String(strokeW),
        "stroke-linecap": "round",
        "stroke-dasharray": String(circ),
        "stroke-dashoffset": String(offset),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      attachTooltip(arc, ring.label, `${ring.detail} (${formatPct(ring.pct)})`);
      nodes.push(arc);
    });

    const svg = svgEl("svg", { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": `${tr("kpiOverall")} ${formatPct(centerPct)}` }, ...nodes);
    return el(
      "div",
      { className: "ring-top-row" },
      el("div", { className: "ring-box" }, svg, el("div", { className: "ring-center" }, el("span", { className: "ring-pct" }, formatPct(centerPct)), el("span", { className: "ring-label" }, centerLabel || tr("ringComplete")))),
      el(
        "div",
        { className: "hairline-list" },
        rings.map((ring) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(ring.tone) } }), ring.label),
            el("span", { className: "mono num" }, `${ring.detail} · ${formatPct(ring.pct)}`)
          )
        )
      )
    );
  }

  function buildBurndownChart(burndown, mode) {
    const series = (burndown && burndown.series) || [];
    if (!series.length || !burndown.totalScope) {
      return el(
        "div",
        { className: "empty-state" },
        el("div", null, tr("bdEmpty")),
        !state.sampleMode
          ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
          : null
      );
    }

    const isBurnup = mode === "burnup";
    const W = 620;
    const H = 224;
    const padL = 34;
    const padR = 16;
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    const maxY = Math.max(1, burndown.totalScope, ...series.map((d) => Math.max(d.ideal || 0, d.scope || 0, d.remaining || 0, d.completed || 0)));

    const xOf = (idx) => padL + (series.length <= 1 ? plotW / 2 : (idx / (series.length - 1)) * plotW);
    const yOf = (val) => padT + plotH - (Math.max(0, val) / maxY) * plotH;

    const gradId = nextId("bdgrad");
    const primaryColor = isBurnup ? "var(--ok)" : "var(--text)";

    const defs = svgEl(
      "defs",
      null,
      svgEl(
        "linearGradient",
        { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" },
        svgEl("stop", { offset: "0%", "stop-color": primaryColor, "stop-opacity": "0.09" }),
        svgEl("stop", { offset: "100%", "stop-color": primaryColor, "stop-opacity": "0.0" })
      )
    );

    const nodes = [defs];

    const yTicks = 4;
    for (let i = 0; i <= yTicks; i++) {
      const val = Math.round((maxY * (yTicks - i)) / yTicks);
      const y = padT + (plotH * i) / yTicks;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === yTicks ? "" : "2 4" }));
      const txt = svgEl("text", { x: String(padL - 8), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      txt.textContent = String(val);
      nodes.push(txt);
    }

    const refPts = series.map((d, i) => ({ x: xOf(i), y: yOf(isBurnup ? d.scope : d.ideal) }));
    const refPath = refPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: refPath, fill: "none", stroke: "var(--text-muted)", opacity: "0.45", "stroke-width": "1.25", "stroke-dasharray": "3 4" }));

    const actualPts = [];
    series.forEach((d, i) => {
      const val = isBurnup ? d.completed : d.remaining;
      if (val !== null && val !== undefined) actualPts.push({ x: xOf(i), y: yOf(val), d, val });
    });

    if (actualPts.length) {
      const lineD = actualPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
      const baseY = padT + plotH;
      const areaD = `${lineD} L${actualPts[actualPts.length - 1].x.toFixed(1)},${baseY} L${actualPts[0].x.toFixed(1)},${baseY} Z`;
      nodes.push(svgEl("path", { d: areaD, fill: `url(#${gradId})` }));
      nodes.push(svgEl("path", { d: lineD, fill: "none", stroke: primaryColor, "stroke-width": "1.85", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    }

    const todayIdx = series.findIndex((d) => d.isToday);
    if (todayIdx >= 0) {
      const tx = xOf(todayIdx);
      nodes.push(svgEl("line", { x1: tx.toFixed(1), y1: padT, x2: tx.toFixed(1), y2: padT + plotH, stroke: "var(--danger)", opacity: "0.55", "stroke-width": "1", "stroke-dasharray": "2 3" }));
    }

    const labelStep = Math.max(1, Math.ceil(series.length / 7));
    series.forEach((d, i) => {
      const x = xOf(i);
      if (i % labelStep === 0 || i === series.length - 1) {
        const lbl = svgEl("text", { x: x.toFixed(1), y: String(H - 6), "text-anchor": "middle", "font-size": "10", fill: d.isToday ? "var(--text)" : "var(--text-muted)", "font-weight": d.isToday ? "600" : "400" });
        lbl.textContent = d.isToday ? tr("today") : d.label;
        nodes.push(lbl);
      }
    });

    actualPts.forEach((pt, idx) => {
      const isLast = idx === actualPts.length - 1;
      if (isLast) {
        nodes.push(svgEl("circle", { cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "3.5", fill: primaryColor }));
      }
      const hit = svgEl("circle", {
        class: "chart-hover-target",
        cx: pt.x.toFixed(1), cy: pt.y.toFixed(1),
        r: "9",
        fill: "transparent",
      });
      const tipLines = isBurnup
        ? [`${tr("bdLegendDone")}: ${pt.d.completed} / ${pt.d.scope}`, `${tr("bdLegendRem")}: ${pt.d.remaining}`]
        : [`${tr("bdLegendRem")}: ${pt.d.remaining}`, `${tr("bdLegendIdeal")}: ${pt.d.ideal} · ${tr("bdLegendDone")}: ${pt.d.completed}`];
      attachTooltip(hit, `${pt.d.date}${pt.d.isToday ? ` · ${tr("today")}` : ""}`, tipLines);
      nodes.push(hit);
    });

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": isBurnup ? tr("burnupTitle") : tr("burndownTitle") }, ...nodes);
  }

  function buildDonutChart(slices, centerValue, centerLabel, ariaLabel) {
    const total = (slices || []).reduce((acc, s) => acc + (s.count || 0), 0);
    if (!total) return el("div", { className: "empty-state" }, tr("donutEmpty"));
    const size = 152;
    const cx = size / 2;
    const cy = size / 2;
    const r = 58;
    const strokeW = 14;
    const circ = 2 * Math.PI * r;
    const gap = slices.length > 1 ? 4 : 0;

    let accFrac = 0;
    const nodes = [svgEl("circle", { cx: String(cx), cy: String(cy), r: String(r), fill: "none", stroke: "var(--surface-subtle)", "stroke-width": String(strokeW) })];

    slices.forEach((sl) => {
      if (!sl.count) return;
      const frac = sl.count / total;
      const segLen = Math.max(2, frac * circ - gap);
      const offset = -accFrac * circ;
      accFrac += frac;
      const arc = svgEl("circle", {
        class: "chart-hover-target",
        cx: String(cx), cy: String(cy), r: String(r),
        fill: "none",
        stroke: toneColor(sl.tone),
        "stroke-width": String(strokeW),
        "stroke-dasharray": `${segLen.toFixed(2)} ${(circ - segLen).toFixed(2)}`,
        "stroke-dashoffset": offset.toFixed(2),
        transform: `rotate(-90 ${cx} ${cy})`,
      });
      attachTooltip(arc, locData(sl.name), `${sl.count} · ${sl.pct}%`);
      nodes.push(arc);
    });

    const svg = svgEl("svg", { class: "ring-svg", viewBox: `0 0 ${size} ${size}`, width: String(size), height: String(size), role: "img", "aria-label": ariaLabel || tr("statusBreakdownTitle") }, ...nodes);
    return el(
      "div",
      { className: "donut-layout" },
      el("div", { className: "donut-box" }, svg, el("div", { className: "ring-center" }, el("span", { className: "ring-pct" }, String(centerValue)), el("span", { className: "ring-label" }, centerLabel))),
      el(
        "div",
        { className: "hairline-list" },
        slices.map((sl) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: toneColor(sl.tone) } }), locData(sl.name)),
            el("span", { className: "mono num" }, `${sl.count} (${sl.pct}%)`)
          )
        )
      )
    );
  }

  function buildFunnelChart(stages) {
    if (!stages || !stages.length || stages.every((s) => !s.count)) {
      return el("div", { className: "empty-state" }, tr("funnelEmpty"));
    }
    return el(
      "div",
      { className: "funnel-list" },
      stages.map((st, idx) => {
        const isLast = idx === stages.length - 1;
        const barBg = isLast
          ? "color-mix(in oklab, var(--ok) 22%, var(--surface))"
          : "var(--border)";
        const stageLbl = locData(st.stage);
        const row = el(
          "div",
          { className: "funnel-stage" },
          el("span", { className: "funnel-stage-name" }, stageLbl),
          el(
            "div",
            { className: "funnel-bar-bg" },
            el("div", { className: "funnel-bar-fill", style: { inlineSize: `${Math.max(6, st.pct || 0)}%`, background: barBg } }),
            el("span", { className: "funnel-bar-hint" }, st.hint || "")
          ),
          el("span", { className: "funnel-metric mono" }, `${st.count} · ${st.pct}%`)
        );
        attachTooltip(row, stageLbl, [`${st.count} (${st.pct}%)`, st.hint || ""]);
        return row;
      })
    );
  }

  function buildHeatmapChart(heatmap) {
    const days = (heatmap && heatmap.days) || [];
    if (!days.length) return el("div", { className: "empty-state" }, tr("heatmapEmpty"));
    const cell = 13;
    const gap = 4;
    const padL = 28;
    const padT = 18;
    const cols = heatmap.weeks || 12;
    const W = padL + cols * (cell + gap) + 4;
    const H = padT + 7 * (cell + gap) + 4;
    const nodes = [];

    const wdLabels = tr("weekdays");
    wdLabels.forEach((lbl, idx) => {
      if (!lbl) return;
      const t = svgEl("text", { x: "2", y: String(padT + idx * (cell + gap) + 10), "font-size": "9", fill: "var(--text-muted)" });
      t.textContent = lbl;
      nodes.push(t);
    });

    const heatColors = ["var(--heat-0)", "var(--heat-1)", "var(--heat-2)", "var(--heat-3)", "var(--heat-4)"];
    days.forEach((d) => {
      const x = padL + d.weekIdx * (cell + gap);
      const y = padT + d.weekday * (cell + gap);
      if (d.weekday === 0 && (d.weekIdx % 3 === 0 || d.weekIdx === cols - 1)) {
        const ml = svgEl("text", { x: String(x), y: "11", "font-size": "9.5", fill: "var(--text-muted)" });
        ml.textContent = d.date.slice(5);
        nodes.push(ml);
      }
      const rect = svgEl("rect", {
        class: "chart-hover-target",
        x: String(x), y: String(y), width: String(cell), height: String(cell), rx: "2",
        fill: heatColors[d.level || 0], opacity: d.isFuture ? "0.3" : "1",
      });
      attachTooltip(rect, d.date, state.lang === "zh" ? `提交 ${d.commits} · 事件 ${d.events}` : `${d.commits} commits · ${d.events} events`);
      nodes.push(rect);
    });

    const svg = svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, style: { maxInlineSize: "345px" }, role: "img", "aria-label": tr("heatmapTitle") }, ...nodes);
    return el(
      "div",
      { className: "heatmap-wrap" },
      svg,
      el(
        "div",
        { className: "heatmap-legend" },
        el("span", null, tr("heatmapSummary", { c: heatmap.totalCommits || 0, e: heatmap.totalEvents || 0 })),
        el("span", { style: { marginInlineStart: "auto" } }, tr("less")),
        ...heatColors.map((c) => el("span", { className: "heat-swatch", style: { background: c } })),
        el("span", null, tr("more"))
      )
    );
  }

  function buildGanttChart(gantt) {
    const allItems = (gantt && gantt.items) || [];
    const q = state.search.trim().toLowerCase();
    const items = allItems.filter((it) => {
      if (state.ganttFilter !== "all" && it.kind !== state.ganttFilter) return false;
      if (q && !`${it.id} ${it.title} ${it.group} ${it.status}`.toLowerCase().includes(q)) return false;
      return true;
    });

    if (!items.length) {
      return el(
        "div",
        { className: "empty-state" },
        el("div", null, tr("ganttEmpty")),
        !state.sampleMode
          ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
          : null
      );
    }

    const ticks = gantt.ticks || [];
    const todayPct = gantt.todayPct;
    const headAxis = el(
      "div",
      { className: "gantt-head-axis" },
      ticks.map((tk) => el("span", { className: "gantt-tick", style: { insetInlineStart: `${tk.pct}%` } }, tk.label)),
      el("div", { className: "gantt-today-pill", style: { insetInlineStart: `${todayPct}%` } }, tr("today"))
    );

    const taskByNum = new Map((snapshot.tasks || []).map((t) => [t.number, t]));
    const reqById = new Map(((snapshot.specs && snapshot.specs.requirements) || []).map((r) => [r.id, r]));

    const rows = items.map((it) => {
      const barTone =
        it.kind === "spec"
          ? "gantt-bar-violet"
          : it.bucket === "completed"
          ? "gantt-bar-ok"
          : it.bucket === "in_progress"
          ? "gantt-bar-warn"
          : "gantt-bar-info";

      const isNarrowBar = (it.widthPct || 0) < 9.5;
      const placeBefore = isNarrowBar && ((it.startPct || 0) + (it.widthPct || 0) > 86);
      const barTextCls = isNarrowBar
        ? (placeBefore ? "gantt-bar-text gantt-bar-text-before" : "gantt-bar-text gantt-bar-text-after")
        : "gantt-bar-text";

      const bar = el(
        "button",
        {
          type: "button",
          className: `gantt-bar ${barTone}`,
          style: { insetInlineStart: `${it.startPct}%`, inlineSize: `${it.widthPct}%` },
          "aria-label": `${it.id} ${it.title} (${it.startDate} → ${it.endDate}, ${it.progressPct}%)`,
          onClick: () => {
            if (it.issueNumber && taskByNum.has(it.issueNumber)) openTaskDetail(taskByNum.get(it.issueNumber));
            else if (it.kind === "spec" && reqById.has(it.id)) openSpecDetail(reqById.get(it.id));
            else showToast(`${it.id} ${it.title}: ${it.startDate} → ${it.endDate} (${it.progressPct}%)`, "ok");
          },
        },
        el("span", { className: "gantt-bar-clip", "aria-hidden": "true" }, el("span", { className: "gantt-bar-fill", style: { inlineSize: `${it.progressPct}%` } })),
        el("span", { className: barTextCls }, `${it.progressPct}%`)
      );

      const dateSrcLbl = it.dateSource && it.dateSource !== "estimated"
        ? tr("dateSourceScheduled", { s: it.dateSource })
        : tr("dateSourceEstimated");
      attachTooltip(bar, `${it.id} ${it.title}`, [
        `${it.startDate} → ${it.endDate} · ${dateSrcLbl}`,
        `${it.status} · ${it.progressPct}%`,
        it.assignees && it.assignees.length ? `${tr("propAssignee")}: ${it.assignees.map((a) => "@" + a).join(", ")}` : it.group,
      ]);

      return el(
        "div",
        { className: "gantt-row" },
        el(
          "div",
          { className: "gantt-row-label" },
          statusIcon(it.bucket),
          el("span", { className: "mono", style: { color: "var(--text-muted)", flex: "none" } }, it.id),
          el("span", { className: "gantt-row-title", title: it.title }, it.title),
          it.assignees && it.assignees[0] ? el("span", { className: "avatar", title: `@${it.assignees[0]}` }, it.assignees[0].slice(0, 1)) : null
        ),
        el(
          "div",
          { className: "gantt-row-track" },
          ticks.map((tk) => el("span", { className: "gantt-gridline", style: { insetInlineStart: `${tk.pct}%` } })),
          el("span", { className: "gantt-today-line", style: { insetInlineStart: `${todayPct}%` } }),
          bar
        )
      );
    });

    return el(
      "div",
      { className: "gantt-shell", tabindex: "0", role: "region", "aria-label": tr("ganttTitle") },
      el("div", { className: "gantt-inner" }, el("div", { className: "gantt-header" }, el("div", { className: "gantt-head-label" }, tr("ganttWorkItems", { n: items.length })), headAxis), ...rows)
    );
  }

  function buildVelocityChart(weeks) {
    if (!weeks || !weeks.length) return el("div", { className: "empty-state" }, tr("velocityEmpty"));
    const W = 560;
    const H = 216;
    const padL = 32;
    const padR = 20;
    const padT = 16;
    const padB = 28;
    const plotW = W - padL - padR;
    const plotH = H - padT - padB;
    // Merged PRs share the left axis with the issue bars (all weekly counts); commits keep their own scale.
    const maxBar = Math.max(1, ...weeks.map((w) => Math.max(w.created || 0, w.completed || 0, w.prsMerged || 0)));
    const maxCommit = Math.max(1, ...weeks.map((w) => w.commits || 0));
    const step = plotW / weeks.length;
    const barW = Math.max(8, Math.min(18, step * 0.27));

    const nodes = [];
    for (let i = 0; i <= 3; i++) {
      const y = padT + (plotH * i) / 3;
      nodes.push(svgEl("line", { x1: padL, y1: y.toFixed(1), x2: W - padR, y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === 3 ? "" : "2 4" }));
      const lbl = svgEl("text", { x: String(padL - 7), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      lbl.textContent = String(Math.round((maxBar * (3 - i)) / 3));
      nodes.push(lbl);
    }

    const trendPts = [];
    const prPts = [];
    weeks.forEach((w, idx) => {
      const cx = padL + idx * step + step / 2;
      const hCreated = ((w.created || 0) / maxBar) * plotH;
      const hDone = ((w.completed || 0) / maxBar) * plotH;

      const r1 = svgEl("rect", { class: "chart-hover-target", x: (cx - barW - 2).toFixed(1), y: (padT + plotH - hCreated).toFixed(1), width: barW.toFixed(1), height: Math.max(2, hCreated).toFixed(1), rx: "3.5", fill: "var(--text-muted)", opacity: w.created ? "0.35" : "0.14" });
      attachTooltip(r1, `${w.week} (${w.startDate})`, [`${tr("legendCreated")}: ${w.created} · ${tr("legendCompleted")}: ${w.completed}`, `PRs: ${w.prsMerged} · Commits: ${w.commits}`]);
      nodes.push(r1);

      const r2 = svgEl("rect", { class: "chart-hover-target", x: (cx + 2).toFixed(1), y: (padT + plotH - hDone).toFixed(1), width: barW.toFixed(1), height: Math.max(2, hDone).toFixed(1), rx: "3.5", fill: "var(--ok)", opacity: w.completed ? "0.88" : "0.18" });
      attachTooltip(r2, `${w.week} (${w.startDate})`, [`${tr("legendCompleted")}: ${w.completed} · ${tr("legendCreated")}: ${w.created}`, `PRs: ${w.prsMerged} · Commits: ${w.commits}`]);
      nodes.push(r2);

      const ty = padT + plotH - ((w.commits || 0) / maxCommit) * (plotH * 0.86);
      trendPts.push({ x: cx, y: ty, w });
      prPts.push({ x: cx, y: padT + plotH - ((w.prsMerged || 0) / maxBar) * plotH, w });

      const xLbl = svgEl("text", { x: cx.toFixed(1), y: String(H - 6), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
      xLbl.textContent = w.week;
      nodes.push(xLbl);
    });

    const trendLine = trendPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: trendLine, fill: "none", stroke: "var(--text)", "stroke-width": "1.6", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    for (const pt of trendPts) {
      const c = svgEl("circle", { class: "chart-hover-target", cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "2.4", fill: "var(--text)" });
      attachTooltip(c, `${pt.w.week} ${tr("legendCommitsTrend")}`, [`Commits: ${pt.w.commits}`, `${tr("legendCompleted")}: ${pt.w.completed} · PRs: ${pt.w.prsMerged}`]);
      nodes.push(c);
    }

    const prLine = prPts.map((p, i) => `${i === 0 ? "M" : "L"}${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(" ");
    nodes.push(svgEl("path", { d: prLine, fill: "none", stroke: "var(--info)", "stroke-width": "1.8", "stroke-dasharray": "5 3", "stroke-linecap": "round", "stroke-linejoin": "round" }));
    for (const pt of prPts) {
      const c = svgEl("circle", { class: "chart-hover-target", cx: pt.x.toFixed(1), cy: pt.y.toFixed(1), r: "2.8", fill: "var(--surface, #fff)", stroke: "var(--info)", "stroke-width": "1.6" });
      attachTooltip(c, `${pt.w.week} ${tr("legendPrsMerged")}`, [`PRs: ${pt.w.prsMerged}`, `${tr("legendCompleted")}: ${pt.w.completed} · Commits: ${pt.w.commits}`]);
      nodes.push(c);
    }

    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": tr("velocityTitle") }, ...nodes);
  }

  function buildWorkloadChart(workload) {
    if (!workload || !workload.length) return el("div", { className: "empty-state" }, tr("workloadEmpty"));
    const maxTotal = Math.max(1, ...workload.map((w) => w.total || 0));
    return el(
      "div",
      { className: "stack" },
      workload.map((w) => {
        const widthPct = (w.total / maxTotal) * 100;
        const doneW = (w.completed / Math.max(1, w.total)) * 100;
        const progW = (w.inProgress / Math.max(1, w.total)) * 100;
        const todoW = (w.todo / Math.max(1, w.total)) * 100;
        const isUnassigned = w.assignee === "Unassigned" || w.assignee === "未分配";
        const displayName = isUnassigned ? tr("unassigned") : `@${w.assignee}`;
        const track = el(
          "div",
          { className: "bar-track bar-track-md", style: { inlineSize: `${Math.max(20, widthPct)}%` } },
          el("div", { className: "bar-seg bar-fill-ok", style: { inlineSize: `${doneW}%` } }),
          el("div", { className: "bar-seg bar-fill-warn", style: { inlineSize: `${progW}%` } }),
          el("div", { className: "bar-seg bar-fill-info", style: { inlineSize: `${todoW}%` } })
        );
        attachTooltip(track, displayName, [`${w.completed}/${w.total} (${w.completionPct}%)`, `${tr("legendDone")} ${w.completed} · ${tr("legendInProgress")} ${w.inProgress} · ${tr("legendTodo")} ${w.todo}`]);
        return el(
          "div",
          { className: "bar-row" },
          el(
            "div",
            { className: "bar-head" },
            el("span", { className: "legend-item" }, el("span", { className: "avatar" }, w.assignee.slice(0, 1)), el("strong", { style: { color: "var(--text)" } }, displayName)),
            el("span", { className: "mono num" }, `${w.completed}/${w.total} (${w.completionPct}%)`)
          ),
          track
        );
      })
    );
  }

  function buildDailyChart(daily) {
    if (!daily || !daily.length) return el("div", { className: "empty-state" }, tr("dailyEmpty"));
    const maxVal = Math.max(1, ...daily.map((d) => d.total || 0));
    const width = 600;
    const height = 176;
    const padL = 32;
    const padB = 26;
    const padT = 14;
    const chartW = width - padL - 12;
    const chartH = height - padB - padT;
    const step = chartW / daily.length;
    const barW = Math.max(9, step * 0.52);

    const defs = svgEl("defs");
    const nodes = [defs];
    for (let i = 0; i <= 2; i++) {
      const y = padT + (chartH * i) / 2;
      nodes.push(svgEl("line", { x1: String(padL), y1: y.toFixed(1), x2: String(width - 8), y2: y.toFixed(1), stroke: "var(--border)", "stroke-dasharray": i === 2 ? "" : "2 4" }));
      const tickLbl = svgEl("text", { x: String(padL - 7), y: (y + 3.5).toFixed(1), "text-anchor": "end", "font-size": "10", fill: "var(--text-muted)" });
      tickLbl.textContent = String(Math.round((maxVal * (2 - i)) / 2));
      nodes.push(tickLbl);
    }

    daily.forEach((d, idx) => {
      const val = Math.max(0, d.total || 0);
      const merged = Math.max(0, d.merged || 0);
      const held = Math.max(0, d.held || 0);
      const other = Math.max(0, val - merged - held);
      const x = padL + idx * step + (step - barW) / 2;
      const baseY = padT + chartH;

      if (val <= 0) {
        const emptyBar = svgEl("rect", { className: "chart-hover-target", x: x.toFixed(1), y: (baseY - 2).toFixed(1), width: barW.toFixed(1), height: "2", rx: "1.5", fill: "var(--surface-subtle)" });
        attachTooltip(emptyBar, d.date, [`Total: 0`, `${tr("dailyLegendMerged")} 0 · ${tr("dailyLegendHeld")} 0 · ${tr("dailyLegendOther")} 0`]);
        nodes.push(emptyBar);
      } else {
        const barH = Math.max(4, (val / maxVal) * chartH);
        const topY = baseY - barH;
        const clipId = nextId("daybar");
        defs.appendChild(
          svgEl("clipPath", { id: clipId }, svgEl("rect", { x: x.toFixed(1), y: topY.toFixed(1), width: barW.toFixed(1), height: barH.toFixed(1), rx: "3.5" }))
        );

        const segs = [
          { count: other, fill: "var(--accent)" },
          { count: merged, fill: "var(--ok)" },
          { count: held, fill: "var(--warn)" },
        ].filter((s) => s.count > 0);

        const minSeg = barH >= segs.length * 3 ? 3 : barH / segs.length;
        const heights = segs.map((s) => (s.count / val) * barH);
        let deficit = 0;
        let surplusPool = 0;
        for (let i = 0; i < heights.length; i++) {
          if (heights[i] < minSeg) {
            deficit += minSeg - heights[i];
            heights[i] = minSeg;
          } else {
            surplusPool += heights[i] - minSeg;
          }
        }
        if (deficit > 0 && surplusPool > 0) {
          for (let i = 0; i < heights.length; i++) {
            if (heights[i] > minSeg) {
              heights[i] -= deficit * ((heights[i] - minSeg) / surplusPool);
            }
          }
        }

        const segNodes = [];
        let cursorY = baseY;
        for (let i = 0; i < segs.length; i++) {
          const sh = i === segs.length - 1 ? Math.max(0, cursorY - topY) : heights[i];
          cursorY -= sh;
          segNodes.push(
            svgEl("rect", {
              x: x.toFixed(1),
              y: cursorY.toFixed(1),
              width: barW.toFixed(1),
              height: Math.max(0.5, sh + 0.4).toFixed(1),
              fill: segs[i].fill,
            })
          );
        }
        const group = svgEl("g", { class: "chart-hover-target", "clip-path": `url(#${clipId})` }, ...segNodes);
        attachTooltip(group, d.date, [
          `Total: ${val}`,
          `${tr("dailyLegendMerged")} ${merged} · ${tr("dailyLegendHeld")} ${held} · ${tr("dailyLegendOther")} ${other}`,
        ]);
        nodes.push(group);
      }

      if (idx % 2 === 0 || idx === daily.length - 1) {
        const lbl = svgEl("text", { x: (x + barW / 2).toFixed(1), y: String(height - 6), "text-anchor": "middle", "font-size": "10", fill: "var(--text-muted)" });
        lbl.textContent = d.date.slice(5);
        nodes.push(lbl);
      }
    });
    return svgEl("svg", { class: "chart-svg", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": tr("dailyTitle") }, ...nodes);
  }

  /* ---- Filtering Helpers ---- */
  function getFilteredTasks() {
    const q = state.search.trim().toLowerCase();
    const tasks = snapshot.tasks || [];
    const filtered = tasks.filter((t) => {
      if (state.hideWayfinder && t.isWayfinder) return false;
      if (state.completionFilter === "completed" && !t.completed) return false;
      if (state.completionFilter === "incomplete" && t.completed) return false;
      if (state.completionFilter === "verify_pending" && !t.verifyPending) return false;
      if (state.completionFilter === "frontier" && !t.isFrontier) return false;
      if (state.completionFilter === "blocked" && !t.isBlocked) return false;
      if (state.completionFilter === "needs_human" && !t.needsHuman) return false;
      if (state.statusFilter !== "all" && t.boardStatus !== state.statusFilter) return false;
      if (state.sprintFilter !== "all") {
        if (state.sprintFilter === "__none__") { if (t.sprint) return false; }
        else if (t.sprint !== state.sprintFilter) return false;
      }
      if (state.assigneeFilter !== "all" && !(t.assignees || []).includes(state.assigneeFilter)) return false;
      if (state.labelFilter !== "all" && !(t.labels || []).some((lb) => lb.name === state.labelFilter)) return false;
      if (state.milestoneFilter !== "all") {
        const msTitle = (t.milestone && t.milestone.title) || "";
        if (msTitle !== state.milestoneFilter) return false;
      }
      if (q) {
        const hay = [`#${t.number}`, t.title, t.boardStatus, t.sprint || "", (t.milestone && t.milestone.title) || "", (t.assignees || []).join(" "), (t.labels || []).map((l) => l.name).join(" "), t.reqDoc ? `${t.reqDoc.id} ${t.reqDoc.path}` : ""].join(" ").toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
    filtered.sort((a, b) => {
      if (state.sortBy === "progress") return (b.progressPct - a.progressPct) || (b.number - a.number);
      if (state.sortBy === "updated") return String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""));
      return b.number - a.number;
    });
    return filtered;
  }

  /* ---- Sidebar, Topbar & Static Chrome i18n ---- */
  function updateActionButtons() {
    const refreshBtn = document.getElementById("refresh-btn");
    const exportBtn = document.getElementById("export-btn");
    const sampleBtn = document.getElementById("sample-toggle-btn");
    const langBtn = document.getElementById("lang-toggle-btn");
    const isLive = runtime.mode === "live";
    if (refreshBtn) {
      refreshBtn.hidden = !isLive;
      refreshBtn.disabled = state.busy;
      const lbl = refreshBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = state.busy ? tr("syncing") : tr("refresh");
    }
    if (exportBtn) {
      exportBtn.disabled = state.busy;
      const lbl = exportBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = isLive ? tr("exportHtml") : tr("downloadJson");
    }
    if (sampleBtn) {
      sampleBtn.setAttribute("aria-pressed", state.sampleMode ? "true" : "false");
      const lbl = sampleBtn.querySelector(".btn-lbl");
      if (lbl) lbl.textContent = state.sampleMode ? tr("exitSample") : tr("samplePreview");
    }
    if (langBtn) {
      const lbl = langBtn.querySelector(".btn-lbl");
      const tag = langBtn.querySelector(".rail-btn-tag");
      if (lbl) lbl.textContent = tr("langLabel");
      if (tag) tag.textContent = tr("langBadge");
    }
  }

  function renderChrome() {
    const p = snapshot.project || {};
    const s = snapshot.summary || {};
    const charts = snapshot.charts || {};
    const sw = charts.sprintWindow || {};

    document.documentElement.lang = state.lang === "zh" ? "zh-CN" : "en";
    document.title = `${p.title || "qstack"} · ${tr("pageSuffix")}`;

    const setText = (id, text) => { const n = document.getElementById(id); if (n) n.textContent = text; };
    setText("rail-views-label", tr("viewsLabel"));
    setText("nav-lbl-overview", tr("navOverview"));
    setText("nav-lbl-timeline", tr("navTimeline"));
    setText("nav-lbl-board", tr("navBoard"));
    setText("nav-lbl-specs", tr("navSpecs"));
    setText("nav-lbl-workspace", tr("navWorkspace"));
    setText("nav-lbl-metrics", tr("navMetrics"));
    setText("view-heading", tr(tabHeadingKey(state.activeTab)));
    setText("theme-lbl-light", tr("lightTheme"));
    setText("theme-lbl-dark", tr("darkTheme"));
    setText("sweep-title", tr("sweepTitle"));
    setText("sweep-cancel-btn", tr("cancel"));
    setText("sweep-confirm-btn", tr("sweepConfirm"));

    const sweepDesc = document.getElementById("sweep-desc");
    if (sweepDesc) {
      clearNode(sweepDesc);
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodyPrefix")));
      sweepDesc.appendChild(el("code", null, "REMOVABLE"));
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodyMid")));
      sweepDesc.appendChild(el("code", null, "qstack worktree sweep --apply"));
      sweepDesc.appendChild(document.createTextNode(tr("sweepBodySuffix")));
    }

    const searchInput = document.getElementById("global-search");
    if (searchInput) searchInput.placeholder = tr("searchPlaceholder");

    const wsName = document.getElementById("workspace-name");
    const wsSlug = document.getElementById("workspace-slug");
    const sprintPill = document.getElementById("sprint-pill");
    const modePill = document.getElementById("mode-pill");
    const warnBtn = document.getElementById("warnings-btn");

    if (wsName) wsName.textContent = p.title || "qstack";
    if (wsSlug) wsSlug.textContent = p.subtitle || p.slug || "";

    if (sprintPill) {
      if (p.currentSprint) {
        sprintPill.hidden = false;
        sprintPill.textContent = p.currentSprint;
      } else {
        sprintPill.hidden = true;
        sprintPill.textContent = "";
      }
    }

    if (modePill) {
      clearNode(modePill);
      if (state.sampleMode) {
        modePill.className = "pill pill-accent";
        modePill.appendChild(el("span", { className: "pill-dot", style: { background: "var(--accent)" } }));
        modePill.appendChild(document.createTextNode(tr("samplePill")));
      } else if (runtime.mode === "live") {
        modePill.className = "pill pill-ok";
        modePill.appendChild(el("span", { className: "pill-dot", style: { background: "var(--ok)" } }));
        modePill.appendChild(document.createTextNode(tr("liveLocal")));
      } else {
        modePill.className = "pill";
        modePill.appendChild(document.createTextNode(`${tr("snapshotPrefix")} · ${formatTime(snapshot.generatedAt)}`));
      }
    }

    const warns = snapshot.warnings || [];
    if (warnBtn) {
      warnBtn.hidden = warns.length === 0;
      const wlbl = warnBtn.querySelector(".btn-lbl");
      if (wlbl) wlbl.textContent = warns.length === 1 ? tr("noticeOne") : tr("noticeMany", { n: warns.length });
    }

    const pulseHost = document.getElementById("rail-pulse");
    if (pulseHost) {
      clearNode(pulseHost);
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("branch")), el("code", null, p.currentBranch || "main")));
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("window")), el("span", { className: "mono num" }, tr("dayProgress", { d: sw.daysElapsed || 0, t: sw.daysTotal || 14 }))));
      pulseHost.appendChild(el("div", { className: "rail-pulse-row" }, el("span", null, tr("updated")), el("span", { className: "mono num" }, formatTime(snapshot.generatedAt))));
    }

    const sampleHost = document.getElementById("sample-banner-host");
    if (sampleHost) {
      clearNode(sampleHost);
      if (state.sampleMode) {
        sampleHost.appendChild(
          el(
            "div",
            { className: "sample-banner", role: "status" },
            el("span", null, tr("sampleBanner")),
            el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(false) }, tr("returnLive"))
          )
        );
      }
    }

    const enabled = new Set(p.sections || ["overview", "timeline", "board", "specs", "workspace", "metrics"]);
    for (const tab of document.querySelectorAll('#main-tablist [role="tab"]')) {
      tab.hidden = !enabled.has(tab.dataset.tab);
    }
    if (!enabled.has(state.activeTab)) selectTab((p.sections || ["overview"])[0] || "overview", false);

    const aq = s.actionQueue || {};
    const specsBadge = aq.unfinished !== undefined ? aq.unfinished : (((s.specs && s.specs.unfinished) || 0) + ((s.roadmap && (s.roadmap.total - s.roadmap.completed)) || 0));
    setText("cnt-timeline", String(((charts.gantt && charts.gantt.items) || []).length));
    setText("cnt-board", String((s.tasks && s.tasks.total) || 0));
    setText("cnt-specs", String(specsBadge));
    setText("cnt-workspace", String(((s.workspace && s.workspace.worktreesTotal) || 0) + ((s.workspace && s.workspace.autopilotTotal) || 0)));
    setText("cnt-metrics", String((snapshot.metrics && snapshot.metrics.stats && snapshot.metrics.stats.totalEvents) || 0));
    updateActionButtons();
  }

  /* ---- Tab 1: Overview ---- */
  function renderOverview() {
    const host = document.getElementById("panel-overview-inner");
    if (!host) return;
    clearNode(host);

    const s = snapshot.summary || {};
    const t = s.tasks || {};
    const sp = s.currentSprint || {};
    const ac = s.acceptanceCriteria || {};
    const specs = s.specs || {};
    const rm = s.roadmap || {};
    const prs = s.prs || {};
    const ws = s.workspace || {};
    const charts = snapshot.charts || {};
    const sw = charts.sprintWindow || {};
    const vel = charts.velocity || [];

    host.appendChild(
      el(
        "section",
        { className: "metrics-strip-wrap" },
        el(
          "div",
          { className: "metrics-strip" },
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiOverall")),
            el("div", { className: "metric-value" }, formatPct(s.overallProgressPct)),
            el("div", { className: "metric-sub" }, locData(s.overallBasis || "—"))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiOpenDone")),
            el("div", { className: "metric-value" }, `${t.incomplete || 0} / ${t.completed || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiActiveTodo", { a: t.inProgress || 0, t: t.todo || 0 }))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiPrs")),
            el("div", { className: "metric-value" }, `${prs.open || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiMergedDraft", { m: prs.merged || 0, d: prs.draft || 0 }))
          ),
          el(
            "div",
            { className: "metric-cell", style: { cursor: "pointer" }, onClick: () => jumpToRequirementsFilter("unfinished", "items") },
            el("div", { className: "metric-label" }, tr("kpiSpecs")),
            el("div", { className: "metric-value" }, `${(specs.completed || 0) + (rm.completed || 0)}/${(specs.activeTotal !== undefined ? specs.activeTotal : (specs.total || 0)) + (rm.total || 0)}`),
            el("div", { className: "metric-sub" }, tr("kpiSpecsRm", { u: (s.actionQueue && s.actionQueue.unfinished) !== undefined ? s.actionQueue.unfinished : (specs.unfinished || 0), v: (s.actionQueue && s.actionQueue.verifyPending) !== undefined ? s.actionQueue.verifyPending : (specs.verifyPending || 0) }))
          ),
          el(
            "div",
            { className: "metric-cell" },
            el("div", { className: "metric-label" }, tr("kpiCode")),
            el("div", { className: "metric-value" }, `${(charts.heatmap && charts.heatmap.totalCommits) || 0}`),
            el("div", { className: "metric-sub" }, tr("kpiCommitsWt", { w: ws.worktreesTotal || 0 }))
          )
        )
      )
    );

    const bd = charts.burndown || {};
    const burndownCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el(
          "div",
          { className: "card-title-group" },
          el("h2", { className: "card-title" }, state.burndownMode === "burnup" ? tr("burnupTitle") : tr("burndownTitle")),
          el("div", { className: "card-sub" }, tr("bdSub", { scope: locData(bd.scopeName || sw.name || "—"), tot: bd.totalScope || 0, rem: bd.remainingNow || 0 }))
        ),
        el(
          "div",
          { className: "seg-group", role: "group", "aria-label": tr("burndownTitle") },
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burndown" ? "true" : "false", onClick: () => { state.burndownMode = "burndown"; renderOverview(); } }, tr("burndownTab")),
          el("button", { type: "button", className: "seg-btn", "aria-pressed": state.burndownMode === "burnup" ? "true" : "false", onClick: () => { state.burndownMode = "burnup"; renderOverview(); } }, tr("burnupTab"))
        )
      ),
      buildBurndownChart(bd, state.burndownMode),
      bd.totalScope
        ? el(
            "div",
            { className: "legend-row", style: { marginBlockStart: "0.6rem" } },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: state.burndownMode === "burnup" ? "var(--ok)" : "var(--text)" } }), state.burndownMode === "burnup" ? tr("bdLegendDone") : tr("bdLegendRem")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dash" }), state.burndownMode === "burnup" ? tr("bdLegendScope") : tr("bdLegendIdeal")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), tr("today"))
          )
        : null
    );

    const overallShort = (t.total || 0) > 0 ? `${t.completed || 0}/${t.total || 0}` : (rm.total || 0) > 0 ? `${rm.completed || 0}/${rm.total || 0}` : `${specs.completed || 0}/${specs.total || 0}`;
    const totalTasks = Math.max(1, t.total || 0);
    const doneShare = (t.total || 0) > 0 ? ((t.completed || 0) / totalTasks) * 100 : (s.overallProgressPct || 0);
    const activeShare = (t.total || 0) > 0 ? ((t.inProgress || 0) / totalTasks) * 100 : 0;

    const healthRows = [
      { label: tr("ringDelivery"), detail: overallShort, pct: s.overallProgressPct, color: "var(--ok)" },
      { label: sp.name ? tr("ringCycle") : tr("ringRoadmap"), detail: sp.name && sp.total > 0 ? `${sp.completed}/${sp.total}` : `${rm.completed || 0}/${rm.total || 0}`, pct: sp.name && sp.total > 0 ? sp.completionPct : rm.completionPct, color: "var(--text-secondary)" },
      { label: ac.total > 0 ? tr("ringAc") : tr("ringSpecs"), detail: ac.total > 0 ? `${ac.completed}/${ac.total}` : `${specs.completed || 0}/${specs.total || 0}`, pct: ac.total > 0 ? ac.completionPct : specs.completionPct, color: "var(--text-muted)" },
    ];

    const ringCard = el(
      "div",
      { className: "card ring-panel" },
      el("div", { className: "card-header", style: { marginBlockEnd: "0" } }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("cycleHealth")), el("div", { className: "card-sub" }, tr("dateTo", { a: sw.startDate || "", b: sw.endDate || "" })))),
      el(
        "div",
        { className: "cycle-hero-stat" },
        el("span", { className: "cycle-big-pct" }, formatPct(s.overallProgressPct)),
        el("span", { className: "card-sub mono num" }, locData(s.overallBasis || "—"))
      ),
      el(
        "div",
        { className: "seg-meter", role: "progressbar", "aria-valuenow": s.overallProgressPct || 0, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": tr("cycleHealth") },
        doneShare > 0 ? el("div", { className: "seg-meter-part", style: { inlineSize: `${doneShare}%`, background: "var(--ok)" } }) : null,
        activeShare > 0 ? el("div", { className: "seg-meter-part", style: { inlineSize: `${activeShare}%`, background: "var(--warn)" } }) : null
      ),
      el(
        "div",
        { className: "hairline-list" },
        healthRows.map((row) =>
          el(
            "div",
            { className: "hairline-row" },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: row.color } }), row.label),
            el("span", { className: "mono num" }, `${row.detail} · ${formatPct(row.pct)}`)
          )
        )
      ),
      barRow(tr("timeElapsed", { d: sw.daysElapsed || 0, t: sw.daysTotal || 14 }), `${sw.timePct || 0}%`, sw.timePct || 0, "bar-fill")
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, burndownCard, ringCard)));

    const openEpics = (snapshot.epics || []).filter((e) => e.open);
    if (openEpics.length) {
      host.appendChild(
        el(
          "section",
          { className: "two-col-container" },
          el(
            "div",
            { className: "card" },
            el(
              "div",
              { className: "card-header" },
              el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("epicsTitle"))),
              el("button", { type: "button", className: "btn btn-sm", onClick: () => { state.boardView = "epics"; selectTab("board", false); renderBoard(); } }, tr("epicsOpenView"))
            ),
            el(
              "div",
              { className: "epic-overview-list" },
              openEpics.slice(0, 6).map((e) => el("div", { className: "epic-overview-row" }, buildEpicHead(e), epicBar(e)))
            )
          )
        )
      );
    }

    const funnelCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("funnelTitle")), el("div", { className: "card-sub" }, tr("funnelSub"))),
        el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("timeline", false) }, tr("openTimeline"))
      ),
      buildFunnelChart(charts.funnel || [])
    );

    const heatmapCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("heatmapTitle")), el("div", { className: "card-sub" }, tr("heatmapSub")))),
      buildHeatmapChart(charts.heatmap || {})
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, funnelCard, heatmapCard)));

    const activeTasks = (snapshot.tasks || []).filter((x) => !x.completed).slice(0, 7);
    const vpCount = (s.actionQueue && s.actionQueue.verifyPending) || 0;
    const activeCard = el(
      "div",
      { className: "card" },
      el(
        "div",
        { className: "card-header" },
        el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("activeIssuesTitle")), el("div", { className: "card-sub" }, tr("activeIssuesSub"))),
        el(
          "div",
          { className: "filter-group" },
          vpCount > 0 ? el("button", { type: "button", className: "btn btn-sm warn-trigger", onClick: () => jumpToRequirementsFilter("verify_pending", "items") }, tr("verifyPendingBtn", { n: vpCount })) : null,
          el("button", { type: "button", className: "btn btn-sm", onClick: () => selectTab("board", false) }, tr("viewBoard"))
        )
      ),
      activeTasks.length
        ? el(
            "div",
            { className: "issue-list" },
            activeTasks.map((task) =>
              el(
                "button",
                { type: "button", className: "issue-row", onClick: () => openTaskDetail(task) },
                statusIcon(task.bucket),
                el("span", { className: "issue-id" }, `#${task.number}`),
                el("span", { className: "issue-title" }, task.title),
                task.verifyPending ? el("span", { className: "pill pill-warn" }, tr("specsVerifyPending")) : null,
                task.linkedPrs && task.linkedPrs.length ? el("span", { className: "pill pill-info" }, `PR #${task.linkedPrs[0].number}`) : null,
                el("span", { className: "mono num", style: { fontSize: "0.75rem", color: "var(--text-muted)", minInlineSize: "34px", textAlign: "end" } }, `${task.progressPct}%`),
                task.assignees && task.assignees[0] ? el("span", { className: "avatar", title: `@${task.assignees[0]}` }, task.assignees[0].slice(0, 1)) : null
              )
            )
          )
        : el("div", { className: "empty-state" }, tr("noOpenIssues"))
    );

    const commits = (snapshot.metrics && snapshot.metrics.recentCommits) || [];
    const commitsCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("recentCommitsTitle")), el("div", { className: "card-sub mono" }, (snapshot.project && snapshot.project.currentBranch) || ""))),
      commits.length
        ? el(
            "div",
            null,
            commits.slice(0, 7).map((c) =>
              el(
                "div",
                { className: "commit-row" },
                el("code", { className: "pill" }, c.shortSha),
                el("span", { style: { flex: "1", minInlineSize: "0", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" } }, c.subject),
                el("span", { className: "card-sub num", style: { whiteSpace: "nowrap" } }, formatTime(c.date))
              )
            )
          )
        : el("div", { className: "empty-state" }, tr("noCommits"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, activeCard, commitsCard)));
  }

  /* ---- Tab 2: Timeline & Analytics ---- */
  function renderTimeline() {
    const host = document.getElementById("panel-timeline-inner");
    if (!host) return;
    clearNode(host);

    const charts = snapshot.charts || {};
    const gantt = charts.gantt || {};

    host.appendChild(
      el(
        "div",
        { className: "card" },
        el(
          "div",
          { className: "card-header" },
          el(
            "div",
            { className: "card-title-group" },
            el("h2", { className: "card-title" }, tr("ganttTitle")),
            el("div", { className: "card-sub" }, tr("ganttSub", { a: gantt.minDate || "—", b: gantt.maxDate || "—" }))
          ),
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("ganttTitle") },
            [["all", tr("filterAll")], ["task", tr("filterTasks")], ["spec", tr("filterSpecs")], ["roadmap", tr("filterMilestones")]].map(([val, lbl]) =>
              el("button", { type: "button", className: "seg-btn", "aria-pressed": state.ganttFilter === val ? "true" : "false", onClick: () => { state.ganttFilter = val; renderTimeline(); } }, lbl)
            )
          )
        ),
        buildGanttChart(gantt),
        el(
          "div",
          { className: "legend-row", style: { marginBlockStart: "0.7rem" } },
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), tr("legendDone")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--warn)" } }), tr("legendInProgress")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--info)" } }), tr("legendTodo")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--violet)" } }), tr("legendSpec")),
          el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--danger)" } }), tr("today"))
        )
      )
    );

    const velCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("velocityTitle")), el("div", { className: "card-sub" }, tr("velocitySub")))),
      buildVelocityChart(charts.velocity || []),
      el(
        "div",
        { className: "legend-row", style: { marginBlockStart: "0.55rem" } },
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--text-muted)", opacity: "0.55" } }), tr("legendCreated")),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), tr("legendCompleted")),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--info)" } }), tr("legendPrsMerged")),
        el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--text)" } }), tr("legendCommitsTrend"))
      )
    );

    const donutCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("statusBreakdownTitle")), el("div", { className: "card-sub" }, tr("statusBreakdownSub")))),
      buildDonutChart(charts.statusDonut || [], (snapshot.summary && snapshot.summary.tasks && snapshot.summary.tasks.total) || 0, tr("donutItems"), tr("statusBreakdownTitle"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, velCard, donutCard)));

    const workloadCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("workloadTitle")), el("div", { className: "card-sub" }, tr("workloadSub")))),
      buildWorkloadChart(charts.workload || [])
    );

    const labels = charts.byLabel || [];
    const areas = charts.byArea || [];
    const breakdownCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header", style: { marginBlockEnd: "0.2rem" } }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("labelsAreasTitle")), el("div", { className: "card-sub" }, tr("labelsAreasSub")))),
      labels.length
        ? el("div", { className: "stack" }, labels.map((lb) => barRow(lb.name, `${lb.completed}/${lb.total} (${lb.completionPct}%)`, lb.completionPct, lb.completionPct >= 100 ? "bar-fill-ok" : "bar-fill", true)))
        : areas.length
        ? el("div", { className: "stack" }, areas.map((a) => barRow(a.name, `${a.completed}/${a.total} (${a.completionPct}%)`, a.completionPct, a.completionPct >= 100 ? "bar-fill-ok" : "bar-fill-violet", true)))
        : el("div", { className: "empty-state" }, tr("labelsAreasEmpty"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, workloadCard, breakdownCard)));
  }

  /* ---- Task Card Builder ---- */
  function buildTaskCard(task) {
    const badges = [];
    if (task.isBlocked) badges.push(el("span", { className: "pill pill-danger" }, `${tr("wfBlockedTag")}${task.openBlockers && task.openBlockers.length ? ` (${task.openBlockers.length})` : ""}`));
    if (task.isFrontier) badges.push(el("span", { className: "pill pill-ok" }, tr("wfFrontierTag")));
    if (task.verifyPending) badges.push(el("span", { className: "pill pill-warn" }, tr("specsVerifyPending")));
    if (task.needsHuman) badges.push(el("span", { className: "pill pill-warn" }, tr("triageBtnHuman")));
    if (task.parent) badges.push(el("span", { className: "pill mono" }, `↑#${task.parent.number}`));
    if (task.priority) badges.push(el("span", { className: "pill" }, task.priority));
    if (task.sprint) badges.push(el("span", { className: "pill pill-accent" }, task.sprint));
    if (task.milestone && task.milestone.title) badges.push(el("span", { className: "pill pill-violet" }, task.milestone.title));
    if (task.subIssues && task.subIssues.total > 0) badges.push(el("span", { className: "pill num" }, `Sub ${task.subIssues.completed}/${task.subIssues.total}`));
    if (task.acceptanceCriteria && task.acceptanceCriteria.total > 0) badges.push(el("span", { className: "pill num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total}`));
    else if (task.acceptanceCriteria && task.acceptanceCriteria.headingsCount > 0) badges.push(el("span", { className: "pill pill-violet num" }, `AC ${task.acceptanceCriteria.headingsCount}`));
    if (task.linkedPrs && task.linkedPrs.length) {
      const p = task.linkedPrs[0];
      badges.push(el("span", { className: p.state === "MERGED" ? "pill pill-ok" : "pill pill-info" }, `PR #${p.number}`));
      if (String(p.mergeable || "").toUpperCase() === "CONFLICTING") badges.push(el("span", { className: "pill pill-danger" }, tr("prConflictBadge")));
      const ciPill = pillForPrChecks(p.checks);
      if (ciPill) badges.push(ciPill);
    }
    if (task.worktree) badges.push(el("span", { className: "pill pill-violet" }, "WT"));

    return el(
      "button",
      { type: "button", className: "task-card", onClick: () => openTaskDetail(task) },
      el("div", { className: "task-card-top" }, el("span", { className: "legend-item" }, statusIcon(task.bucket), el("span", { className: "mono" }, `#${task.number}`)), task.assignees && task.assignees[0] ? el("span", { className: "avatar", title: `@${task.assignees[0]}` }, task.assignees[0].slice(0, 1)) : null),
      el("div", { className: "task-card-title" }, task.title),
      barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill"),
      badges.length ? el("div", { className: "task-card-meta" }, badges) : null,
      task.latestStatusNote
        ? el(
            "div",
            { className: "task-note-preview" },
            el(
              "span",
              { className: "task-note-preview-text" },
              String(task.latestStatusNote.body || "").replace(/\*\*([^*]+)\*\*/g, "$1").replace(/\n{2,}/g, "\n").trim()
            )
          )
        : null
    );
  }

  /* ---- Tab 3: Board & Issues ---- */
  function buildBoardViewSwitch() {
    const views = [
      ["kanban", tr("viewKanban")],
      ["table", tr("viewList")],
      ["hierarchy", tr("viewHierarchy")],
      ["epics", tr("viewEpics")],
    ];
    return el(
      "div",
      { className: "seg-group", role: "group", "aria-label": tr("viewKanban") },
      views.map(([val, text]) =>
        el("button", { type: "button", className: "seg-btn", "aria-pressed": state.boardView === val ? "true" : "false", onClick: () => { state.boardView = val; syncHashFromState(); renderBoard(); } }, text)
      )
    );
  }

  function findTask(number) {
    return (snapshot.tasks || []).find((t) => t.number === number) || null;
  }

  function epicBar(epic) {
    const total = epic.total || 0;
    const doneW = total ? (epic.done / total) * 100 : 0;
    const progW = total ? (epic.inProgress / total) * 100 : 0;
    return el(
      "div",
      { className: "bar-track bar-track-md", role: "progressbar", "aria-valuenow": epic.pct || 0, "aria-valuemin": 0, "aria-valuemax": 100, "aria-label": `#${epic.number} ${epic.title}` },
      doneW > 0 ? el("div", { className: "bar-seg bar-fill-ok", style: { inlineSize: `${doneW}%` } }) : null,
      progW > 0 ? el("div", { className: "bar-seg bar-fill-warn", style: { inlineSize: `${progW}%` } }) : null
    );
  }

  function openEpic(epic) {
    const task = findTask(epic.number);
    if (task) openTaskDetail(task);
    else if (safeHref(epic.url)) window.open(safeHref(epic.url), "_blank", "noopener");
  }

  function buildEpicHead(epic) {
    return el(
      "div",
      { className: "epic-head" },
      statusIcon(epic.open ? (epic.inProgress ? "in_progress" : "todo") : "completed"),
      el("span", { className: "issue-id" }, `#${epic.number}`),
      el("button", { type: "button", className: "epic-title", onClick: () => openEpic(epic) }, epic.title),
      epic.blocked ? el("span", { className: "pill pill-danger" }, tr("epicsBlocked", { n: epic.blocked })) : null,
      epic.assignees && epic.assignees[0] ? el("span", { className: "avatar", title: `@${epic.assignees[0]}` }, epic.assignees[0].slice(0, 1)) : null,
      el("span", { className: "mono num epic-ratio" }, `${epic.done}/${epic.total}`),
      el("span", { className: "mono num epic-pct" }, formatPct(epic.pct))
    );
  }

  function buildEpicChildRow(child) {
    const task = child.fetched ? findTask(child.number) : null;
    const href = safeHref(child.url);
    return el(
      "button",
      {
        type: "button",
        className: "issue-row issue-child-row",
        onClick: () => {
          if (task) openTaskDetail(task);
          else if (href) window.open(href, "_blank", "noopener");
        },
      },
      statusIcon(child.bucket),
      el("span", { className: "issue-id" }, `#${child.number}`),
      el("span", { className: "issue-title" }, child.title),
      child.isBlocked && child.bucket !== "completed" ? el("span", { className: "pill pill-danger" }, tr("wfBlockedTag")) : null,
      child.boardStatus ? pillForStatus(child.boardStatus, child.bucket === "completed") : null,
      child.assignees && child.assignees[0] ? el("span", { className: "avatar", title: `@${child.assignees[0]}` }, child.assignees[0].slice(0, 1)) : null
    );
  }

  function buildEpicCard(epic) {
    const expanded = state.epicsExpanded.has(epic.number);
    const details = el(
      "details",
      { className: "q-disclosure epic-children", open: expanded },
      el("summary", null, tr("epicsSubIssues", { n: epic.total })),
      el(
        "div",
        { className: "issue-list" },
        (epic.children || []).map((c) => buildEpicChildRow(c)),
        epic.hiddenChildren > 0 ? el("div", { className: "card-sub epic-hidden" }, tr("epicsHiddenChildren", { n: epic.hiddenChildren })) : null
      )
    );
    details.addEventListener("toggle", () => {
      if (details.open) state.epicsExpanded.add(epic.number);
      else state.epicsExpanded.delete(epic.number);
    });
    return el(
      "div",
      { className: "card epic-card" },
      buildEpicHead(epic),
      epicBar(epic),
      el(
        "div",
        { className: "card-sub mono num" },
        tr("epicsCounts", { d: epic.done, p: epic.inProgress, t: epic.todo })
      ),
      details
    );
  }

  function renderEpicsView(host) {
    const epics = snapshot.epics || [];
    const closedCount = epics.filter((e) => !e.open).length;
    const q = (state.search || "").trim().toLowerCase();
    const shown = epics.filter((e) => (state.epicsShowClosed || e.open) && (!q || `#${e.number} ${e.title}`.toLowerCase().includes(q)));
    host.appendChild(
      el(
        "div",
        { className: "filter-bar" },
        el(
          "div",
          { className: "filter-group" },
          closedCount > 0
            ? el(
                "button",
                {
                  type: "button",
                  className: "btn btn-sm",
                  "aria-pressed": state.epicsShowClosed ? "true" : "false",
                  onClick: () => { state.epicsShowClosed = !state.epicsShowClosed; renderBoard(); },
                },
                tr("epicsShowClosed", { n: closedCount })
              )
            : null
        ),
        el("div", { className: "filter-group" }, buildBoardViewSwitch())
      )
    );
    if (!shown.length) {
      host.appendChild(el("div", { className: "empty-state" }, tr("epicsEmpty")));
      return;
    }
    host.appendChild(el("div", { className: "epic-list" }, shown.map((e) => buildEpicCard(e))));
  }

  function renderBoard() {
    const host = document.getElementById("panel-board-inner");
    if (!host) return;
    clearNode(host);

    const filters = snapshot.filters || {};
    const p = snapshot.project || {};
    const tSum = (snapshot.summary && snapshot.summary.tasks) || {};
    const mkSelect = (label, value, options, onChange) =>
      el("select", { className: "select", "aria-label": label, onChange: (e) => { onChange(e.target.value); syncHashFromState(); renderBoard(); } }, options.map((opt) => el("option", { value: opt.value, selected: opt.value === value }, opt.label)));

    const statusOpts = [{ value: "all", label: tr("allStatuses") }].concat((filters.statuses || []).map((st) => ({ value: st, label: st })));
    const sprintOpts = [{ value: "all", label: tr("allCycles") }, { value: "__none__", label: tr("noCycle") }].concat((filters.sprints || []).map((sp) => ({ value: sp, label: sp === p.currentSprint ? `${sp}${tr("currentSuffix")}` : sp })));
    const assigneeOpts = [{ value: "all", label: tr("allAssignees") }].concat((filters.assignees || []).map((a) => ({ value: a, label: `@${a}` })));
    const labelOpts = [{ value: "all", label: tr("allLabels") }].concat((filters.labels || []).map((lb) => ({ value: lb, label: lb })));
    const milestoneOpts = [{ value: "all", label: tr("allMilestones") }].concat((filters.milestones || []).map((ms) => ({ value: ms, label: ms })));

    if (state.boardView === "epics") {
      renderEpicsView(host);
      return;
    }

    const filtered = getFilteredTasks();
    const doneCnt = filtered.filter((x) => x.completed).length;

    host.appendChild(
      el(
        "div",
        { className: "filter-bar" },
        el(
          "div",
          { className: "filter-group" },
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("colStatus") },
            [
              ["all", tr("boardAll", { n: (snapshot.tasks || []).length })],
              ["incomplete", tr("boardOpen", { n: tSum.incomplete || 0 })],
              ["frontier", tr("boardFrontier", { n: tSum.frontier || 0 })],
              ["blocked", tr("boardBlocked", { n: tSum.blocked || 0 })],
              ["verify_pending", tr("boardVerify", { n: tSum.verifyPending || 0 })],
              ["needs_human", tr("boardNeedsHuman", { n: tSum.needsHuman || 0 })],
              ["completed", tr("boardDone", { n: tSum.completed || 0 })],
            ].map(([val, text]) => el("button", { type: "button", className: "seg-btn", "aria-pressed": state.completionFilter === val ? "true" : "false", onClick: () => { state.completionFilter = val; syncHashFromState(); renderBoard(); } }, text))
          ),
          mkSelect(tr("allStatuses"), state.statusFilter, statusOpts, (v) => { state.statusFilter = v; }),
          mkSelect(tr("allCycles"), state.sprintFilter, sprintOpts, (v) => { state.sprintFilter = v; }),
          (filters.milestones && filters.milestones.length) ? mkSelect(tr("allMilestones"), state.milestoneFilter, milestoneOpts, (v) => { state.milestoneFilter = v; }) : null,
          mkSelect(tr("allAssignees"), state.assigneeFilter, assigneeOpts, (v) => { state.assigneeFilter = v; }),
          mkSelect(tr("allLabels"), state.labelFilter, labelOpts, (v) => { state.labelFilter = v; }),
          (tSum.wayfinderCount || 0) > 0
            ? el(
                "button",
                {
                  type: "button",
                  className: "btn btn-sm",
                  "aria-pressed": state.hideWayfinder ? "true" : "false",
                  style: state.hideWayfinder ? { borderColor: "var(--accent)", background: "var(--accent-soft)", color: "var(--accent)" } : null,
                  onClick: () => { state.hideWayfinder = !state.hideWayfinder; renderBoard(); },
                },
                tr("hideWayfinder")
              )
            : null
        ),
        el(
          "div",
          { className: "filter-group" },
          canWriteGithubNow() ? el("button", { type: "button", className: "btn btn-sm btn-primary", onClick: () => openCreateIssueDrawer({}) }, tr("createIssueBtn")) : null,
          mkSelect(tr("sortNum"), state.sortBy, [{ value: "number", label: tr("sortNum") }, { value: "progress", label: tr("sortProg") }, { value: "updated", label: tr("sortUpd") }], (v) => { state.sortBy = v; }),
          buildBoardViewSwitch()
        )
      )
    );

    if (!filtered.length) {
      host.appendChild(
        el(
          "div",
          { className: "empty-state" },
          el("div", null, (snapshot.tasks || []).length ? tr("emptyFilteredIssues") : tr("emptyRepoIssues")),
          !(snapshot.tasks || []).length && !state.sampleMode
            ? el("button", { type: "button", className: "btn btn-sm", onClick: () => toggleSampleMode(true) }, tr("enableSample"))
            : null
        )
      );
      return;
    }

    if (state.boardView === "kanban") {
      const order = p.statusOrder || ["In Progress", "Todo", "Done"];
      const groups = new Map();
      for (const st of order) groups.set(st, []);
      for (const task of filtered) {
        const key = task.boardStatus || "Todo";
        if (!groups.has(key)) groups.set(key, []);
        groups.get(key).push(task);
      }
      const cols = [];
      for (const [st, items] of groups.entries()) {
        if (!items.length && !order.includes(st)) continue;
        cols.push(
          el(
            "section",
            { className: "kanban-col", "aria-label": `${st} (${items.length})` },
            el("div", { className: "kanban-col-head" }, el("span", null, st), el("span", { className: "pill num" }, String(items.length))),
            items.length ? items.map((task) => buildTaskCard(task)) : el("div", { className: "card-sub", style: { padding: "0.75rem 0.25rem", textAlign: "center" } }, tr("emptyCol"))
          )
        );
      }
      host.appendChild(el("div", { className: "kanban-grid" }, ...cols));
    } else if (state.boardView === "hierarchy") {
      const byNum = new Map(filtered.map((t) => [t.number, t]));
      const childrenByParent = new Map();
      const roots = [];
      for (const t of filtered) {
        if (t.parent && byNum.has(t.parent.number)) {
          if (!childrenByParent.has(t.parent.number)) childrenByParent.set(t.parent.number, []);
          childrenByParent.get(t.parent.number).push(t);
        } else {
          roots.push(t);
        }
      }
      const mkRow = (task, isChild) =>
        el(
          "button",
          { type: "button", className: `issue-row ${isChild ? "issue-child-row" : ""}`.trim(), onClick: () => openTaskDetail(task) },
          statusIcon(task.bucket),
          el("span", { className: "issue-id" }, `#${task.number}`),
          el("span", { className: "issue-title" }, task.title),
          task.isBlocked ? el("span", { className: "pill pill-danger" }, tr("wfBlockedTag")) : null,
          task.isFrontier ? el("span", { className: "pill pill-ok" }, tr("wfFrontierTag")) : null,
          task.subIssues && task.subIssues.total > 0 ? el("span", { className: "pill num" }, `Sub ${task.subIssues.completed}/${task.subIssues.total}`) : null,
          pillForStatus(task.boardStatus, task.completed),
          el("span", { className: "mono num", style: { fontSize: "0.75rem", color: "var(--text-muted)", minInlineSize: "34px", textAlign: "end" } }, `${task.progressPct}%`)
        );

      const treeNodes = [];
      for (const r of roots) {
        treeNodes.push(mkRow(r, false));
        const kids = childrenByParent.get(r.number) || [];
        for (const k of kids) treeNodes.push(mkRow(k, true));
      }
      host.appendChild(el("div", { className: "card" }, el("div", { className: "issue-list" }, ...treeNodes)));
    } else {
      const tableStyle = {
        "--label-2": JSON.stringify(tr("colStatus")),
        "--label-3": JSON.stringify(tr("colProgress")),
        "--label-4": JSON.stringify(tr("colCycle")),
        "--label-5": JSON.stringify(tr("colAcSub")),
        "--label-6": JSON.stringify(tr("colPrLocal")),
        "--label-7": JSON.stringify(tr("colAssignee")),
      };
      host.appendChild(
        el(
          "div",
          { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "tasks-table-cap" },
          el(
            "table",
            { className: "data-table", style: tableStyle },
            el("caption", { id: "tasks-table-cap" }, tr("tasksCap", { n: filtered.length, o: filtered.length - doneCnt, d: doneCnt })),
            el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colIssue")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colProgress")), el("th", { scope: "col" }, tr("colCycle")), el("th", { scope: "col" }, tr("colAcSub")), el("th", { scope: "col" }, tr("colPrLocal")), el("th", { scope: "col" }, tr("colAssignee")))),
            el(
              "tbody",
              null,
              filtered.map((task) =>
                el(
                  "tr",
                  { className: "clickable", onClick: () => openTaskDetail(task) },
                  el(
                    "th",
                    { scope: "row" },
                    el("span", { className: "mono", style: { marginInlineEnd: "0.45rem", color: "var(--text-muted)" } }, `#${task.number}`),
                    task.isBlocked ? el("span", { className: "pill pill-danger", style: { marginInlineEnd: "0.35rem" } }, tr("wfBlockedTag")) : null,
                    task.isFrontier ? el("span", { className: "pill pill-ok", style: { marginInlineEnd: "0.35rem" } }, tr("wfFrontierTag")) : null,
                    task.title
                  ),
                  el("td", null, pillForStatus(task.boardStatus, task.completed)),
                  el("td", { style: { minInlineSize: "130px" } }, barRow(progressSourceLabel(task.progressSource), `${task.progressPct}%`, task.progressPct, task.completed ? "bar-fill-ok" : "bar-fill")),
                  el("td", null, task.sprint ? el("span", { className: "pill pill-accent" }, task.sprint) : (task.milestone && task.milestone.title ? el("span", { className: "pill pill-violet" }, task.milestone.title) : "—")),
                  el("td", { className: "num" }, `AC ${task.acceptanceCriteria.completed}/${task.acceptanceCriteria.total} · Sub ${task.subIssues.completed}/${task.subIssues.total}`),
                  el("td", null, el("div", { className: "task-card-meta" }, (task.linkedPrs || []).slice(0, 2).map((pr) => el("span", { className: pr.state === "MERGED" ? "pill pill-ok" : (String(pr.mergeable || "").toUpperCase() === "CONFLICTING" ? "pill pill-danger" : "pill pill-info") }, `PR #${pr.number}`)), task.worktree ? el("span", { className: "pill pill-violet" }, "WT") : null)),
                  el("td", null, (task.assignees || []).map((a) => `@${a}`).join(", ") || "—")
                )
              )
            )
          )
        )
      );
    }
  }

  /* ---- Tab 4: Requirements, ACs & Todos Workbench ---- */
  function inferTaskArea(task) {
    for (const lb of task.labels || []) {
      const m = /^area:\s*(.+)$/i.exec(lb.name || "");
      if (m) return m[1].trim().toLowerCase();
    }
    if ((task.labels || []).some((l) => /security/i.test(l.name || ""))) return "security";
    return "issues";
  }

  function inferTaskPriority(task) {
    for (const lb of task.labels || []) {
      const m = /^(P[0-4])$/i.exec((lb.name || "").trim());
      if (m) return m[1].toUpperCase();
    }
    return null;
  }

  function getUnifiedRequirements() {
    const specs = snapshot.specs || {};
    const reqs = specs.requirements || [];
    const tasks = snapshot.tasks || [];
    const taskByNum = new Map(tasks.map((t) => [t.number, t]));
    const items = [];

    for (const r of reqs) {
      const linkedTask = r.linkedIssue ? taskByNum.get(r.linkedIssue.number) : null;
      const specAc = r.acceptanceCriteria || { total: 0, completed: 0, pct: null, items: [], headingsCount: 0, headings: [] };
      const effAc = specAc.total > 0 ? specAc : (linkedTask && linkedTask.acceptanceCriteria && linkedTask.acceptanceCriteria.total > 0 ? linkedTask.acceptanceCriteria : specAc);
      const pendingAc = Math.max(0, (effAc.total || 0) - (effAc.completed || 0));
      const followupPendingAc = (r.pendingFollowups || []).reduce((acc, f) => acc + (f.pendingAcCount || 0), 0);
      items.push({
        kind: "spec",
        key: `spec:${r.path}`,
        id: r.id,
        title: r.title,
        subtitle: r.path,
        area: r.area || "general",
        status: r.status || "planned",
        archiveReason: r.archiveReason || null,
        verifyPending: Boolean(r.verifyPending || r.status === "verify_pending"),
        priority: r.priority || (linkedTask ? inferTaskPriority(linkedTask) : null),
        release: r.release || null,
        computedState: r.computedState || null,
        ac: effAc,
        acEditableLocal: specAc.total > 0,
        headingsCount: specAc.headingsCount || 0,
        pendingAcCount: pendingAc,
        followupCount: (r.pendingFollowups || []).length,
        followupPendingAc,
        progressPct: effAc.total > 0 ? (effAc.pct || 0) : (linkedTask ? linkedTask.progressPct : (r.status === "completed" ? 100 : r.status === "verify_pending" ? 85 : r.status === "in_progress" ? 40 : 0)),
        issueNumber: r.linkedIssue ? r.linkedIssue.number : r.issue,
        issueUrl: r.linkedIssue ? r.linkedIssue.url : null,
        updatedAt: (linkedTask && linkedTask.updatedAt) || r.updatedAt || "",
        rawSpec: r,
        rawTask: linkedTask,
      });
    }

    for (const t of tasks) {
      if (t.reqDoc) continue; // Already merged onto its Requirement Doc above.
      const status = t.completed ? "completed" : t.verifyPending ? "verify_pending" : t.bucket === "in_progress" ? "in_progress" : "planned";
      const ac = t.acceptanceCriteria || { total: 0, completed: 0, pct: null, items: [] };
      items.push({
        kind: "issue",
        key: `issue:${t.number}`,
        id: `#${t.number}`,
        title: t.title,
        subtitle: (t.labels || []).map((l) => l.name).slice(0, 4).join(" · "),
        area: inferTaskArea(t),
        status,
        archiveReason: null,
        verifyPending: Boolean(t.verifyPending),
        priority: inferTaskPriority(t),
        release: null,
        computedState: t.boardStatus,
        ac,
        acEditableLocal: false,
        headingsCount: 0,
        pendingAcCount: Math.max(0, (ac.total || 0) - (ac.completed || 0)),
        followupCount: 0,
        followupPendingAc: 0,
        progressPct: t.progressPct || 0,
        issueNumber: t.number,
        issueUrl: t.url,
        updatedAt: t.updatedAt || "",
        rawSpec: null,
        rawTask: t,
      });
    }

    return items;
  }

  function openTodoRefTarget(refText) {
    const raw = String(refText || "").trim();
    if (!raw) return;
    const im = /^#?(\d+)$/.exec(raw);
    if (im) {
      const num = parseInt(im[1], 10);
      const t = (snapshot.tasks || []).find((x) => x.number === num);
      if (t) { openTaskDetail(t); return; }
    }
    const upper = raw.toUpperCase();
    const r = ((snapshot.specs && snapshot.specs.requirements) || []).find((x) => String(x.id || "").toUpperCase() === upper);
    if (r) { openSpecDetail(r); return; }
    const searchInput = document.getElementById("global-search");
    if (searchInput) {
      searchInput.value = raw;
      state.search = raw;
      renderSearchResults(true);
    }
  }

  function buildAcQueueGroups() {
    const q = state.search.trim().toLowerCase();
    const groups = [];
    const tasks = snapshot.tasks || [];
    const reqs = (snapshot.specs && snapshot.specs.requirements) || [];
    const roadmap = snapshot.roadmap || {};
    const canWriteGh = canWriteGithubNow();

    for (const t of tasks) {
      if (t.completed && !state.acQueueShowChecked) continue;
      // Avoid duplicating local Spec checkboxes inherited onto the task (`reqs` loop below owns them).
      if (t.acInheritedFromSpec) continue;
      const ac = t.acceptanceCriteria || { total: 0, completed: 0, items: [] };
      if (!ac.items || !ac.items.length) continue;
      const visibleItems = ac.items.filter((it) => {
        if (!state.acQueueShowChecked && it.checked) return false;
        if (q && !`${t.number} ${t.title} ${it.text}`.toLowerCase().includes(q)) return false;
        return true;
      });
      if (!visibleItems.length) continue;
      groups.push({
        source: "github",
        editable: canWriteGh,
        editableKind: canWriteGh ? "github" : null,
        rawTask: t,
        verifyPending: Boolean(t.verifyPending),
        id: `#${t.number}`,
        title: t.title,
        statusPill: t.verifyPending ? el("span", { className: "pill pill-warn" }, tr("specsVerifyPending")) : pillForStatus(t.boardStatus, t.completed),
        acVerificationStatus: (t.acVerification || {}).status || null,
        url: t.url,
        cliCmd: `qstack task status --issue ${t.number}`,
        filePath: null,
        pendingCount: visibleItems.filter((x) => !x.checked).length,
        items: visibleItems.map((it) => ({ checked: Boolean(it.checked), text: it.text, line: it.line || null })),
        onInspect: () => openTaskDetail(t),
      });
    }

    for (const r of reqs) {
      if (r.status === "archived") continue;
      if (r.status === "completed" && !state.acQueueShowChecked) continue;
      const ac = r.acceptanceCriteria || { total: 0, completed: 0, items: [], headings: [] };
      if (ac.items && ac.items.length) {
        const visibleItems = ac.items.filter((it) => {
          if (!state.acQueueShowChecked && it.checked) return false;
          if (q && !`${r.id} ${r.title} ${r.path} ${it.text}`.toLowerCase().includes(q)) return false;
          return true;
        });
        if (visibleItems.length) {
          groups.push({
            source: "local",
            editable: true,
            editableKind: "local",
            verifyPending: Boolean(r.verifyPending || r.status === "verify_pending"),
            id: r.id,
            title: r.title,
            statusPill: pillForSpecStatus(r),
            acVerificationStatus: (r.acVerification || {}).status || null,
            url: r.linkedIssue ? r.linkedIssue.url : null,
            cliCmd: r.linkedIssue ? `qstack task status --issue ${r.linkedIssue.number}` : null,
            filePath: r.path,
            pendingCount: visibleItems.filter((x) => !x.checked).length,
            items: visibleItems.map((it) => ({ checked: Boolean(it.checked), text: it.text, line: it.line || null })),
            onInspect: () => openSpecDetail(r),
          });
        }
      } else if (ac.headings && ac.headings.length && r.status !== "completed") {
        const visibleHeadings = ac.headings.filter((hd) => !q || `${r.id} ${r.title} ${hd.id} ${hd.title}`.toLowerCase().includes(q));
        if (visibleHeadings.length) {
          groups.push({
            source: "headings",
            editable: false,
            editableKind: null,
            verifyPending: Boolean(r.verifyPending || r.status === "verify_pending"),
            id: r.id,
            title: r.title,
            statusPill: pillForSpecStatus(r),
            acVerificationStatus: (r.acVerification || {}).status || null,
            url: r.linkedIssue ? r.linkedIssue.url : null,
            cliCmd: r.linkedIssue ? `qstack task status --issue ${r.linkedIssue.number}` : null,
            filePath: r.path,
            pendingCount: visibleHeadings.length,
            items: visibleHeadings.map((hd) => ({ checked: false, text: `${hd.id} — ${hd.title}`, line: hd.line || null, isHeading: true })),
            onInspect: () => openSpecDetail(r),
          });
        }
      }
    }

    if (roadmap.phases && roadmap.phases.length) {
      for (const ph of roadmap.phases) {
        const visibleItems = (ph.items || []).filter((it) => {
          if (!state.acQueueShowChecked && it.done) return false;
          if (q && !`${ph.name} ${it.title}`.toLowerCase().includes(q)) return false;
          return true;
        });
        if (!visibleItems.length) continue;
        groups.push({
          source: "local",
          editable: Boolean(roadmap.editable),
          editableKind: roadmap.editable ? "local" : null,
          verifyPending: false,
          id: "ROADMAP",
          title: ph.name,
          statusPill: el("span", { className: "pill pill-violet" }, tr("roadmapTitle")),
          url: null,
          cliCmd: null,
          filePath: roadmap.file,
          pendingCount: visibleItems.filter((x) => !x.done).length,
          items: visibleItems.map((it) => ({ checked: Boolean(it.done), text: it.title, line: it.line || null })),
          onInspect: null,
        });
      }
    }

    groups.sort((a, b) => {
      if (a.verifyPending !== b.verifyPending) return a.verifyPending ? -1 : 1;
      const srcRank = (s) => (s === "local" ? 0 : s === "github" ? 1 : 2);
      if (srcRank(a.source) !== srcRank(b.source)) return srcRank(a.source) - srcRank(b.source);
      return b.pendingCount - a.pendingCount;
    });
    return groups;
  }

  function renderSpecs() {
    const host = document.getElementById("panel-specs-inner");
    if (!host) return;
    clearNode(host);

    const specs = snapshot.specs || {};
    const roadmap = snapshot.roadmap || {};
    const todos = snapshot.todos || { file: ".work/dashboard-todos.json", items: [], total: 0, completed: 0, open: 0 };
    const wf = snapshot.wayfinder || { maps: [], tickets: [] };
    const s = snapshot.summary || {};
    const spSum = s.specs || {};
    const aq = s.actionQueue || {};
    const q = state.search.trim().toLowerCase();
    const canEditLocal = runtime.mode === "live" && !state.sampleMode;

    const unifiedAll = getUnifiedRequirements();
    const unlinkedOpenIssues = unifiedAll.filter((it) => it.kind === "issue" && it.status !== "completed" && it.status !== "archived").length;
    const unfinishedSpecsCnt = spSum.unfinished !== undefined ? spSum.unfinished : unifiedAll.filter((it) => it.kind === "spec" && it.status !== "completed" && it.status !== "archived").length;
    const unfinishedTotal = aq.unfinished !== undefined ? aq.unfinished : (unfinishedSpecsCnt + unlinkedOpenIssues);
    const verifyPendingTotal = aq.verifyPending !== undefined ? aq.verifyPending : unifiedAll.filter((it) => it.status === "verify_pending").length;
    const pendingIssueAcs = (snapshot.tasks || []).filter((t) => !t.completed).reduce((acc, t) => acc + (t.pendingAcCount || 0), 0);
    const pendingLocalAcs = (specs.requirements || []).filter((r) => r.status !== "completed" && r.status !== "archived" && !r.linkedIssue).reduce((acc, r) => acc + Math.max(0, (r.acceptanceCriteria.total || 0) - (r.acceptanceCriteria.completed || 0)), 0) + Math.max(0, (roadmap.total || 0) - (roadmap.completed || 0));
    const pendingAcsTotal = aq.pendingAcs !== undefined ? aq.pendingAcs : (pendingIssueAcs + pendingLocalAcs);
    const roadmapOpen = Math.max(0, (roadmap.total || 0) - (roadmap.completed || 0));
    const todosAndRoadmapOpen = (todos.open || 0) + roadmapOpen;

    // 1. Action KPI Strip (4 interactive focus tiles).
    host.appendChild(
      el(
        "section",
        { className: "action-kpi-strip" },
        el(
          "button",
          {
            type: "button",
            className: "action-kpi-tile",
            "aria-pressed": state.specTab === "items" && state.specFilter === "unfinished" ? "true" : "false",
            onClick: () => { state.specTab = "items"; state.specFilter = "unfinished"; renderSpecs(); },
          },
          el("div", { className: "metric-label" }, tr("kpiUnfinishedTitle")),
          el("div", { className: "metric-value" }, String(unfinishedTotal)),
          el("div", { className: "metric-sub" }, tr("kpiUnfinishedSub", { s: unfinishedSpecsCnt, i: unlinkedOpenIssues }))
        ),
        el(
          "button",
          {
            type: "button",
            className: `action-kpi-tile ${verifyPendingTotal > 0 ? "action-kpi-tile-warn" : ""}`,
            "aria-pressed": state.specTab === "items" && state.specFilter === "verify_pending" ? "true" : "false",
            onClick: () => { state.specTab = "items"; state.specFilter = "verify_pending"; renderSpecs(); },
          },
          el("div", { className: "metric-label" }, tr("kpiVerifyTitle")),
          el("div", { className: "metric-value" }, String(verifyPendingTotal)),
          el("div", { className: "metric-sub" }, tr("kpiVerifySub"))
        ),
        el(
          "button",
          {
            type: "button",
            className: "action-kpi-tile",
            "aria-pressed": state.specTab === "ac_queue" ? "true" : "false",
            onClick: () => { state.specTab = "ac_queue"; renderSpecs(); },
          },
          el("div", { className: "metric-label" }, tr("kpiPendingAcTitle")),
          el("div", { className: "metric-value" }, String(pendingAcsTotal)),
          el("div", { className: "metric-sub" }, tr("kpiPendingAcSub", { i: pendingIssueAcs, l: pendingLocalAcs }))
        ),
        el(
          "button",
          {
            type: "button",
            className: "action-kpi-tile",
            "aria-pressed": state.specTab === "todos" ? "true" : "false",
            onClick: () => { state.specTab = "todos"; renderSpecs(); },
          },
          el("div", { className: "metric-label" }, tr("kpiLocalTodosTitle")),
          el("div", { className: "metric-value" }, String(todosAndRoadmapOpen)),
          el("div", { className: "metric-sub" }, tr("kpiLocalTodosSub", { t: todos.open || 0, r: roadmapOpen }))
        )
      )
    );

    // 2. Sub-view switcher.
    const triage = snapshot.triage || { attentionCount: 0, readyForAgentCount: 0, readyForHumanCount: 0, outOfScope: [] };
    const drift = snapshot.drift || { total: 0, high: 0, medium: 0, low: 0, items: [] };
    const triageDriftCnt = (triage.attentionCount || 0) + (drift.total || 0);
    const docsCnt = (specs.adrs || []).length + (specs.designs || []).length + (wf.maps || []).length + (wf.tickets || []).length;
    host.appendChild(
      el(
        "div",
        { className: "row-between" },
        el(
          "div",
          { className: "seg-group", role: "group", "aria-label": tr("headSpecs") },
          [
            ["items", tr("reqSubItems")],
            ["ac_queue", tr("reqSubAcQueue", { n: pendingAcsTotal })],
            ["triage_drift", tr("reqSubTriageDrift", { n: triageDriftCnt })],
            ["todos", tr("reqSubTodos", { n: todosAndRoadmapOpen })],
            ["docs", tr("reqSubDocs", { n: docsCnt })],
          ].map(([val, lbl]) =>
            el("button", { type: "button", className: "seg-btn", "aria-pressed": state.specTab === val ? "true" : "false", onClick: () => { state.specTab = val; syncHashFromState(); renderSpecs(); } }, lbl)
          )
        ),
        spSum.archived ? el("span", { className: "card-sub mono" }, tr("kpiSpecsArchivedNote", { s: spSum.activeTotal || 0, a: spSum.archived || 0 })) : null
      )
    );

    // 3A. Sub-view: Unfinished Requirements & Specs Table.
    if (state.specTab === "items") {
      const areasSeen = sortedUnique(unifiedAll.filter((it) => it.status !== "archived").map((it) => it.area));
      const mkSel = (label, value, options, onChange) =>
        el("select", { className: "select", "aria-label": label, onChange: (e) => { onChange(e.target.value); renderSpecs(); } }, options.map((opt) => el("option", { value: opt.value, selected: opt.value === value }, opt.label)));

      const filtered = unifiedAll.filter((it) => {
        if (state.specFilter === "unfinished" && (it.status === "completed" || it.status === "archived")) return false;
        if (state.specFilter === "verify_pending" && it.status !== "verify_pending") return false;
        if (state.specFilter === "in_progress" && it.status !== "in_progress") return false;
        if (state.specFilter === "planned" && it.status !== "planned") return false;
        if (state.specFilter === "completed" && it.status !== "completed") return false;
        if (state.specFilter === "archived" && it.status !== "archived") return false;
        if (state.specSourceFilter !== "all" && it.kind !== state.specSourceFilter) return false;
        if (state.specAreaFilter !== "all" && it.area !== state.specAreaFilter) return false;
        if (state.specOnlyUncheckedAc && it.pendingAcCount <= 0) return false;
        if (q && !`${it.id} ${it.title} ${it.subtitle} ${it.area} ${it.status} ${it.computedState || ""}`.toLowerCase().includes(q)) return false;
        return true;
      });

      const statusRank = { verify_pending: 0, in_progress: 1, planned: 2, completed: 3, archived: 4 };
      const prioRank = { P0: 0, P1: 1, P2: 2, P3: 3, P4: 4 };
      filtered.sort((a, b) => {
        if (state.specSortBy === "pending_ac") {
          return (b.pendingAcCount - a.pendingAcCount) || ((statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9)) || String(b.updatedAt).localeCompare(String(a.updatedAt));
        }
        if (state.specSortBy === "updated") {
          return String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""));
        }
        if (state.specSortBy === "id") {
          return String(a.id).localeCompare(String(b.id), undefined, { numeric: true });
        }
        return (
          ((statusRank[a.status] ?? 9) - (statusRank[b.status] ?? 9)) ||
          (b.pendingAcCount - a.pendingAcCount) ||
          ((prioRank[a.priority] ?? 9) - (prioRank[b.priority] ?? 9)) ||
          String(b.updatedAt || "").localeCompare(String(a.updatedAt || ""))
        );
      });

      host.appendChild(
        el(
          "div",
          { className: "filter-bar" },
          el(
            "div",
            { className: "filter-group" },
            el(
              "div",
              { className: "seg-group", role: "group", "aria-label": tr("colStatus") },
              [
                ["unfinished", tr("specsUnfinished")],
                ["verify_pending", tr("specsVerifyPending")],
                ["in_progress", tr("specsInProgress")],
                ["planned", tr("specsPlanned")],
                ["completed", tr("specsDone")],
                ["archived", tr("specsArchived")],
                ["all", tr("filterAll")],
              ].map(([val, lbl]) =>
                el("button", { type: "button", className: "seg-btn", "aria-pressed": state.specFilter === val ? "true" : "false", onClick: () => { state.specFilter = val; renderSpecs(); } }, lbl)
              )
            )
          ),
          el(
            "div",
            { className: "filter-group" },
            mkSel(tr("srcAll"), state.specSourceFilter, [{ value: "all", label: tr("srcAll") }, { value: "spec", label: tr("srcSpecs") }, { value: "issue", label: tr("srcIssues") }], (v) => { state.specSourceFilter = v; }),
            mkSel(tr("allAreas"), state.specAreaFilter, [{ value: "all", label: tr("allAreas") }].concat(areasSeen.map((a) => ({ value: a, label: a }))), (v) => { state.specAreaFilter = v; }),
            el(
              "button",
              {
                type: "button",
                className: "btn btn-sm",
                "aria-pressed": state.specOnlyUncheckedAc ? "true" : "false",
                style: state.specOnlyUncheckedAc ? { borderColor: "var(--accent)", background: "var(--accent-soft)", color: "var(--accent)" } : null,
                onClick: () => { state.specOnlyUncheckedAc = !state.specOnlyUncheckedAc; renderSpecs(); },
              },
              tr("onlyUncheckedAc")
            ),
            mkSel(
              tr("sortUrgency"),
              state.specSortBy,
              [
                { value: "urgency", label: tr("sortUrgency") },
                { value: "pending_ac", label: tr("sortPendingAc") },
                { value: "updated", label: tr("sortUpd") },
                { value: "id", label: tr("sortNum") },
              ],
              (v) => { state.specSortBy = v; }
            )
          )
        )
      );

      host.appendChild(
        el(
          "div",
          { className: "card stack" },
          filtered.length
            ? el(
                "div",
                { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "specs-table-cap" },
                el(
                  "table",
                  {
                    className: "data-table",
                    style: {
                      "--label-2": JSON.stringify(tr("colArea")),
                      "--label-3": JSON.stringify(tr("colStatus")),
                      "--label-4": JSON.stringify(tr("colAcProg")),
                      "--label-5": JSON.stringify(tr("colSizeDesign")),
                    },
                  },
                  el("caption", { id: "specs-table-cap" }, tr("specsCap", { n: filtered.length })),
                  el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colSpec")), el("th", { scope: "col" }, tr("colArea")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colAcProg")), el("th", { scope: "col" }, tr("colSizeDesign")))),
                  el(
                    "tbody",
                    null,
                    filtered.map((it) => {
                      const statusBadge = it.kind === "spec"
                        ? pillForSpecStatus(it.rawSpec)
                        : it.status === "verify_pending"
                        ? el("span", { className: "pill pill-warn" }, tr("specsVerifyPending"))
                        : pillForStatus(it.rawTask.boardStatus, it.rawTask.completed);

                      const acCell = it.ac && it.ac.total > 0
                        ? el(
                            "div",
                            { className: "stack", style: { gap: "0.28rem" } },
                            barRow(`${it.ac.completed}/${it.ac.total}`, formatPct(it.ac.pct), it.ac.pct || 0, it.pendingAcCount === 0 ? "bar-fill-ok" : it.verifyPending ? "bar-fill-warn" : "bar-fill-violet"),
                            it.pendingAcCount > 0 ? el("span", { className: "pill pill-warn num", style: { alignSelf: "flex-start" } }, tr("acLeft", { n: it.pendingAcCount })) : null
                          )
                        : it.headingsCount > 0
                        ? el(
                            "div",
                            { className: "stack", style: { gap: "0.25rem" } },
                            el("span", { className: "pill pill-violet num", style: { alignSelf: "flex-start" } }, tr("acHeadingsCount", { n: it.headingsCount })),
                            it.rawTask ? barRow(`${it.rawTask.progressPct}%`, progressSourceLabel(it.rawTask.progressSource), it.rawTask.progressPct, it.rawTask.completed ? "bar-fill-ok" : "bar-fill") : null
                          )
                        : it.rawTask
                        ? barRow(progressSourceLabel(it.rawTask.progressSource), `${it.rawTask.progressPct}%`, it.rawTask.progressPct, it.rawTask.completed ? "bar-fill-ok" : "bar-fill")
                        : "—";

                      return el(
                        "tr",
                        {
                          className: "clickable",
                          onClick: () => {
                            if (it.rawSpec) openSpecDetail(it.rawSpec);
                            else if (it.rawTask) openTaskDetail(it.rawTask);
                          },
                        },
                        el(
                          "th",
                          { scope: "row" },
                          el(
                            "div",
                            { className: "spec-cell-main" },
                            el(
                              "div",
                              null,
                              el("span", { className: it.kind === "spec" ? "pill pill-violet" : "pill", style: { marginInlineEnd: "0.4rem" } }, it.id),
                              it.priority ? el("span", { className: "pill", style: { marginInlineEnd: "0.35rem" } }, it.priority) : null,
                              it.title
                            ),
                            it.subtitle ? el("div", { className: "card-sub mono" }, it.subtitle) : null
                          )
                        ),
                        el("td", null, it.area),
                        el(
                          "td",
                          null,
                          el(
                            "div",
                            { className: "task-card-meta" },
                            statusBadge,
                            it.release ? el("span", { className: "pill mono" }, it.release) : null,
                            it.followupCount > 0 ? el("span", { className: "pill pill-warn num" }, `+${it.followupCount} follow-up`) : null
                          )
                        ),
                        el("td", { style: { minInlineSize: "145px" } }, acCell),
                        el(
                          "td",
                          null,
                          el(
                            "div",
                            { className: "task-card-meta" },
                            it.issueUrl
                              ? el("a", { href: safeHref(it.issueUrl), target: "_blank", rel: "noopener noreferrer", className: "pill pill-info", onClick: (e) => e.stopPropagation() }, `#${it.issueNumber}`)
                              : it.issueNumber
                              ? el("span", { className: "mono" }, `#${it.issueNumber}`)
                              : null,
                            it.rawSpec && it.rawSpec.design ? el("span", { className: it.rawSpec.design.exists ? "pill pill-ok" : "pill pill-danger" }, it.rawSpec.design.exists ? "Design" : tr("missing")) : null,
                            it.rawSpec && it.rawSpec.overMaxLines ? el("span", { className: "pill pill-danger num" }, tr("overLimitWarn", { n: it.rawSpec.lines, m: it.rawSpec.maxLines })) : null,
                            it.rawSpec && it.rawSpec.linkedIssues && it.rawSpec.linkedIssues.length > 1 ? el("span", { className: "pill pill-info num" }, `${it.rawSpec.linkedIssues.length} issues`) : null,
                            (it.rawSpec && it.rawSpec.acEvidenceRefs && it.rawSpec.acEvidenceRefs.length) || (it.rawTask && it.rawTask.acEvidenceRefs && it.rawTask.acEvidenceRefs.length) ? el("span", { className: "pill pill-ok num" }, "Evidence") : null,
                            canEditLocal
                              ? el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: (e) => { e.stopPropagation(); jumpToAddTodo(it.id); } }, "+ Todo")
                              : null
                          )
                        )
                      );
                    })
                  )
                )
              )
            : el("div", { className: "empty-state" }, el("div", null, tr("specsEmpty")))
        )
      );
      return;
    }

    // 3B. Sub-view: Flat Pending AC & Verification Queue.
    if (state.specTab === "ac_queue") {
      const allGroups = buildAcQueueGroups();
      const visibleGroups = allGroups.filter((g) => {
        if (state.acQueueFilter === "verify_pending" && !g.verifyPending) return false;
        if (state.acQueueFilter === "local" && g.source !== "local") return false;
        if (state.acQueueFilter === "github" && g.source !== "github") return false;
        if (state.acQueueFilter === "headings" && g.source !== "headings") return false;
        if (state.acQueueFilter === "all" && g.source === "headings" && !g.verifyPending) return false;
        return true;
      });

      host.appendChild(
        el(
          "div",
          { className: "filter-bar" },
          el(
            "div",
            { className: "seg-group", role: "group", "aria-label": tr("kpiPendingAcTitle") },
            [
              ["all", tr("acQueueAll")],
              ["verify_pending", tr("acQueueVerify")],
              ["local", tr("acQueueLocal")],
              ["github", tr("acQueueGithub")],
              ["headings", tr("acQueueHeadings")],
            ].map(([val, lbl]) =>
              el("button", { type: "button", className: "seg-btn", "aria-pressed": state.acQueueFilter === val ? "true" : "false", onClick: () => { state.acQueueFilter = val; renderSpecs(); } }, lbl)
            )
          ),
          el(
            "button",
            {
              type: "button",
              className: "btn btn-sm",
              "aria-pressed": state.acQueueShowChecked ? "true" : "false",
              style: state.acQueueShowChecked ? { borderColor: "var(--accent)", background: "var(--accent-soft)", color: "var(--accent)" } : null,
              onClick: () => { state.acQueueShowChecked = !state.acQueueShowChecked; renderSpecs(); },
            },
            tr("showChecked")
          )
        )
      );

      if (!visibleGroups.length) {
        host.appendChild(el("div", { className: "empty-state" }, tr("acQueueEmpty")));
        return;
      }

      host.appendChild(
        el(
          "div",
          { className: "stack" },
          visibleGroups.map((g) =>
            el(
              "section",
              { className: "ac-group-card" },
              el(
                "div",
                { className: "ac-group-head" },
                el(
                  "button",
                  {
                    type: "button",
                    className: "ac-group-title-btn",
                    onClick: () => { if (g.onInspect) g.onInspect(); },
                  },
                  g.statusPill,
                  el("span", { className: "mono", style: { color: "var(--text-muted)", flex: "none" } }, g.id),
                  el("span", { className: "ac-group-title-text", title: g.title }, g.title)
                ),
                el(
                  "div",
                  { className: "task-card-meta" },
                  el("span", { className: g.editable ? "pill pill-ok" : "pill" }, g.editableKind === "github" ? tr("githubCheckboxEditableTag") : (g.editable ? tr("acEditableTag") : tr("acGithubTag"))),
                  g.acVerificationStatus === "evidenced"
                    ? el("span", { className: "pill pill-ok" }, tr("acVerifEvidenced"))
                    : g.acVerificationStatus === "declared"
                      ? el("span", { className: "pill pill-warn" }, tr("acVerifDeclared"))
                      : null,
                  el("span", { className: "pill pill-warn num" }, tr("acLeft", { n: g.pendingCount })),
                  g.cliCmd ? el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand(g.cliCmd, "CLI") }, "CLI") : null,
                  g.url ? el("a", { href: safeHref(g.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm" }, "GitHub") : null,
                  canEditLocal ? el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => jumpToAddTodo(g.id) }, "+ Todo") : null
                )
              ),
              el(
                "div",
                { className: "ac-group-list" },
                g.items.map((it) => {
                  if (g.editableKind === "local" && canEditLocal && g.filePath && it.line) {
                    return el(
                      "label",
                      { className: "ac-check-row ac-check-row-interactive" },
                      el("input", {
                        type: "checkbox",
                        className: "ac-native-cb",
                        checked: Boolean(it.checked),
                        onChange: (e) => toggleLocalCheckbox(g.filePath, it.line, it.text, Boolean(e.target.checked)),
                      }),
                      el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                    );
                  }
                  if (g.editableKind === "github" && g.rawTask && it.line) {
                    return el(
                      "label",
                      { className: "ac-check-row ac-check-row-interactive" },
                      el("input", {
                        type: "checkbox",
                        className: "ac-native-cb",
                        checked: Boolean(it.checked),
                        onChange: (e) => toggleGithubCheckbox(g.rawTask, it.line, it.text, Boolean(e.target.checked)),
                      }),
                      el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                    );
                  }
                  return el(
                    "div",
                    { className: "ac-check-row" },
                    el("span", { className: `check-box ${it.checked ? "done" : ""}`, "aria-hidden": "true" }, it.checked ? "✓" : ""),
                    el("span", { className: `check-text ${it.checked ? "done" : ""}` }, it.text)
                  );
                })
              )
            )
          )
        )
      );
      return;
    }

    // 3B-2. Sub-view: Triage Intake Queue & Consistency Drift Health.
    if (state.specTab === "triage_drift") {
      const canWriteGh = canWriteGithubNow();
      const driftItems = (drift.items || []).filter((d) => !q || `${d.title} ${d.detail} ${d.ref || ""} ${d.category}`.toLowerCase().includes(q));
      const sevLabel = (sev) => (sev === "high" ? tr("driftHigh") : sev === "medium" ? tr("driftMedium") : tr("driftLow"));
      const sevPillCls = (sev) => (sev === "high" ? "pill pill-danger" : sev === "medium" ? "pill pill-warn" : "pill pill-info");

      const driftCard = el(
        "div",
        { className: "card stack" },
        el(
          "div",
          { className: "card-header" },
          el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("driftTitle", { n: driftItems.length })), el("div", { className: "card-sub" }, tr("driftSub"))),
          el(
            "div",
            { className: "task-card-meta" },
            drift.high ? el("span", { className: "pill pill-danger num" }, `${tr("driftHigh")} ${drift.high}`) : null,
            drift.medium ? el("span", { className: "pill pill-warn num" }, `${tr("driftMedium")} ${drift.medium}`) : null,
            drift.low ? el("span", { className: "pill pill-info num" }, `${tr("driftLow")} ${drift.low}`) : null
          )
        ),
        driftItems.length
          ? el(
              "div",
              { className: "stack" },
              driftItems.map((d) =>
                el(
                  "div",
                  { className: `drift-item drift-item-${d.severity}` },
                  el(
                    "div",
                    { className: "stack", style: { gap: "0.2rem", flex: "1" } },
                    el("div", { className: "task-card-meta" }, el("span", { className: sevPillCls(d.severity) }, sevLabel(d.severity)), d.ref ? el("span", { className: "pill mono" }, d.ref) : null, el("strong", null, d.title)),
                    el("div", { className: "card-sub" }, d.detail)
                  ),
                  el(
                    "div",
                    { className: "task-card-meta" },
                    d.issueNumber ? el("button", { type: "button", className: "btn btn-sm", onClick: () => openTaskByNumber(d.issueNumber) }, tr("inspectIssueBtn", { n: d.issueNumber })) : null,
                    d.specPath ? el("button", { type: "button", className: "btn btn-sm", onClick: () => openSpecByIdOrPath(d.specPath) }, "Spec") : null,
                    d.cliHint ? el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => copyCommand(d.cliHint, "CLI") }, "CLI") : null
                  )
                )
              )
            )
          : el("div", { className: "empty-state" }, tr("driftEmpty"))
      );

      const renderTriageBucket = (label, list, pillCls) => {
        const items = (list || []).filter((it) => !q || `#${it.number} ${it.title} ${(it.labels || []).join(" ")}`.toLowerCase().includes(q));
        if (!items.length) return null;
        return el(
          "div",
          { className: "stack" },
          el("div", { className: "triage-bucket-head" }, el("span", { className: pillCls || "pill" }, label)),
          items.map((it) =>
            el(
              "div",
              { className: "wf-ticket-row" },
              el(
                "div",
                { className: "task-card-meta", style: { flex: "1", minInlineSize: "0" } },
                el("span", { className: "mono", style: { color: "var(--text-muted)" } }, `#${it.number}`),
                el("button", { type: "button", className: "inline-link-btn", onClick: () => openTaskByNumber(it.number) }, it.title),
                ...(it.labels || []).slice(0, 3).map((lb) => el("span", { className: "pill" }, lb))
              ),
              el(
                "div",
                { className: "task-card-meta" },
                canWriteGh
                  ? el("button", { type: "button", className: "btn btn-sm", onClick: () => updateGithubLabels(it.number, ["ready-for-agent"], ["needs-triage", "needs-info"]) }, tr("triageBtnAgent"))
                  : null,
                canWriteGh
                  ? el("button", { type: "button", className: "btn btn-sm", onClick: () => updateGithubLabels(it.number, ["ready-for-human"], ["needs-triage", "needs-info"]) }, tr("triageBtnHuman"))
                  : null,
                safeHref(it.url) ? el("a", { href: safeHref(it.url), target: "_blank", rel: "noopener noreferrer", className: "btn btn-sm btn-ghost" }, "GitHub") : null
              )
            )
          )
        );
      };

      const triageSections = [
        renderTriageBucket(tr("triageConflicts", { n: (triage.conflicts || []).length }), triage.conflicts, "pill pill-danger"),
        renderTriageBucket(tr("triageInfoReplied", { n: (triage.needsInfoReplied || []).length }), triage.needsInfoReplied, "pill pill-warn"),
        renderTriageBucket(tr("triageUnlabeled", { n: (triage.unlabeled || []).length }), triage.unlabeled, "pill pill-warn"),
        renderTriageBucket(tr("triageNeedsTriage", { n: (triage.needsTriage || []).length }), triage.needsTriage, "pill pill-info"),
        renderTriageBucket(tr("triageReadyAgent", { n: (triage.readyForAgent || []).length }), triage.readyForAgent, "pill pill-ok"),
        renderTriageBucket(tr("triageReadyHuman", { n: (triage.readyForHuman || []).length }), triage.readyForHuman, "pill pill-violet"),
        renderTriageBucket(tr("triageInfoWaiting", { n: (triage.needsInfoWaiting || []).length }), triage.needsInfoWaiting, "pill"),
      ].filter(Boolean);

      const oosList = triage.outOfScope || [];
      const triageCard = el(
        "div",
        { className: "card stack" },
        el(
          "div",
          { className: "card-header" },
          el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("triageTitle", { n: triage.attentionCount || 0 })), el("div", { className: "card-sub" }, tr("triageSub")))
        ),
        triageSections.length ? el("div", { className: "stack" }, ...triageSections) : el("div", { className: "empty-state" }, tr("triageEmpty")),
        oosList.length
          ? el(
              "details",
              { className: "q-disclosure" },
              el("summary", null, tr("triageOutOfScope", { n: oosList.length })),
              el(
                "div",
                { className: "stack", style: { marginBlockStart: "0.45rem" } },
                oosList.map((o) =>
                  el(
                    "div",
                    { className: "check-item row-between" },
                    el("button", { type: "button", className: "inline-link-btn", onClick: () => openDocDetail(o.path, o.title) }, o.title),
                    el("span", { className: "card-sub mono" }, o.path)
                  )
                )
              )
            )
          : null
      );

      host.appendChild(driftCard);
      host.appendChild(triageCard);
      return;
    }

    // 3C. Sub-view: Local Todos & Milestone Roadmap.
    if (state.specTab === "todos") {
      const allTodoItems = todos.items || [];
      const filteredTodos = allTodoItems.filter((it) => {
        if (state.todoFilter === "open" && it.done) return false;
        if (state.todoFilter === "done" && !it.done) return false;
        if (q && !`${it.text} ${it.ref || ""} ${it.category || ""} ${it.priority || ""}`.toLowerCase().includes(q)) return false;
        return true;
      });

      let formNode = null;
      if (canEditLocal) {
        const textInp = el("input", { type: "text", id: "todo-text-input", className: "todo-input", placeholder: tr("todoPlaceholder"), maxlength: "400", required: true });
        const refInp = el("input", { type: "text", id: "todo-ref-input", className: "todo-ref-input", placeholder: tr("todoRefPlaceholder"), value: state.todoDraftRef || "", maxlength: "60" });
        const catSel = el(
          "select",
          { className: "select", "aria-label": tr("todoCatTodo") },
          el("option", { value: "verify", selected: true }, tr("todoCatVerify")),
          el("option", { value: "followup" }, tr("todoCatFollowup")),
          el("option", { value: "todo" }, tr("todoCatTodo"))
        );
        const prioSel = el(
          "select",
          { className: "select", "aria-label": tr("propPriority") },
          el("option", { value: "" }, tr("propPriority")),
          el("option", { value: "P0" }, "P0"),
          el("option", { value: "P1" }, "P1"),
          el("option", { value: "P2" }, "P2"),
          el("option", { value: "P3" }, "P3")
        );
        formNode = el(
          "form",
          {
            className: "todo-form",
            onSubmit: async (e) => {
              e.preventDefault();
              const textVal = (textInp.value || "").trim();
              if (!textVal) return;
              state.todoDraftRef = "";
              await mutateLocalTodoAction(
                { action: "add", text: textVal, ref: (refInp.value || "").trim(), category: catSel.value, priority: prioSel.value },
                "toastTodoAdded"
              );
            },
          },
          el("div", { className: "todo-form-row" }, textInp, refInp, catSel, prioSel, el("button", { type: "submit", className: "btn btn-primary btn-sm" }, tr("todoAddBtn")))
        );
      } else {
        formNode = el("div", { className: "card-sub" }, tr("todoStaticHint"));
      }

      const catPill = (cat) => {
        if (cat === "verify") return el("span", { className: "pill pill-warn" }, tr("todoCatVerify"));
        if (cat === "followup") return el("span", { className: "pill pill-violet" }, tr("todoCatFollowup"));
        return el("span", { className: "pill" }, tr("todoCatTodo"));
      };

      host.appendChild(
        el(
          "div",
          { className: "card stack" },
          el(
            "div",
            { className: "card-header" },
            el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("todosTitle", { o: todos.open || 0, t: todos.total || 0 })), el("div", { className: "card-sub mono" }, todos.file || ".work/dashboard-todos.json")),
            el(
              "div",
              { className: "seg-group", role: "group", "aria-label": tr("kpiLocalTodosTitle") },
              [
                ["open", tr("todoOpenTab", { n: todos.open || 0 })],
                ["done", tr("todoDoneTab", { n: todos.completed || 0 })],
                ["all", tr("todoAllTab", { n: todos.total || 0 })],
              ].map(([val, lbl]) =>
                el("button", { type: "button", className: "seg-btn", "aria-pressed": state.todoFilter === val ? "true" : "false", onClick: () => { state.todoFilter = val; renderSpecs(); } }, lbl)
              )
            )
          ),
          formNode,
          filteredTodos.length
            ? el(
                "div",
                { className: "stack" },
                filteredTodos.map((it) => {
                  if (canEditLocal && state.editingTodoId === it.id) {
                    const eTxt = el("input", { type: "text", className: "todo-input", value: it.text, maxlength: "400", required: true });
                    const eRef = el("input", { type: "text", className: "todo-ref-input", value: it.ref || "", placeholder: tr("todoRefPlaceholder"), maxlength: "60" });
                    const eCat = el(
                      "select",
                      { className: "select", "aria-label": tr("todoCatTodo") },
                      el("option", { value: "verify", selected: it.category === "verify" }, tr("todoCatVerify")),
                      el("option", { value: "followup", selected: it.category === "followup" }, tr("todoCatFollowup")),
                      el("option", { value: "todo", selected: it.category === "todo" }, tr("todoCatTodo"))
                    );
                    const ePrio = el(
                      "select",
                      { className: "select", "aria-label": tr("propPriority") },
                      el("option", { value: "", selected: !it.priority }, tr("propPriority")),
                      ...["P0", "P1", "P2", "P3"].map((pr) => el("option", { value: pr, selected: it.priority === pr }, pr))
                    );
                    return el(
                      "form",
                      {
                        className: "todo-row",
                        onSubmit: async (e) => {
                          e.preventDefault();
                          const nextText = (eTxt.value || "").trim();
                          if (!nextText) return;
                          state.editingTodoId = null;
                          await mutateLocalTodoAction(
                            { action: "edit", id: it.id, text: nextText, ref: (eRef.value || "").trim(), category: eCat.value, priority: ePrio.value },
                            "toastTodoUpdated"
                          );
                        },
                      },
                      el(
                        "div",
                        { className: "todo-edit-row" },
                        eTxt,
                        eRef,
                        eCat,
                        ePrio,
                        el("button", { type: "submit", className: "btn btn-sm btn-primary" }, tr("saveBtn")),
                        el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => { state.editingTodoId = null; renderSpecs(); } }, tr("cancel"))
                      )
                    );
                  }
                  const canPromoteGh = canWriteGithubNow();
                  return el(
                    "div",
                    { className: "todo-row" },
                    canEditLocal
                      ? el("input", {
                          type: "checkbox",
                          className: "ac-native-cb",
                          checked: Boolean(it.done),
                          "aria-label": it.text,
                          onChange: (e) => mutateLocalTodoAction({ action: "toggle", id: it.id, done: Boolean(e.target.checked) }, "toastTodoUpdated"),
                        })
                      : el("span", { className: `check-box ${it.done ? "done" : ""}`, "aria-hidden": "true" }, it.done ? "✓" : ""),
                    el(
                      "div",
                      { className: "todo-row-main" },
                      catPill(it.category),
                      it.priority ? el("span", { className: "pill" }, it.priority) : null,
                      it.ref ? el("button", { type: "button", className: "todo-ref-chip", onClick: () => openTodoRefTarget(it.ref) }, it.ref) : null,
                      el("span", { className: `check-text ${it.done ? "done" : ""}` }, it.text)
                    ),
                    canEditLocal
                      ? el(
                          "div",
                          { className: "task-card-meta" },
                          !it.done
                            ? el(
                                "button",
                                {
                                  type: "button",
                                  className: "btn btn-sm btn-ghost",
                                  onClick: () => {
                                    if (canPromoteGh) {
                                      const lbs = it.category === "verify" ? ["verify-later"] : [];
                                      if (it.priority) lbs.push(it.priority);
                                      openCreateIssueDrawer({
                                        title: it.text,
                                        body: `${it.ref ? `Refs ${it.ref}\n\n` : ""}## Acceptance Criteria\n- [ ] ${it.text}\n`,
                                        labels: lbs,
                                        todoId: it.id,
                                      });
                                    } else {
                                      const slugFlag = snapshot.project && snapshot.project.slug ? ` --repo ${snapshot.project.slug}` : "";
                                      copyCommand(`gh issue create${slugFlag} --title ${JSON.stringify(it.text)}`, "gh issue create");
                                    }
                                  },
                                },
                                tr("promoteToIssueBtn")
                              )
                            : null,
                          el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => { state.editingTodoId = it.id; renderSpecs(); } }, tr("editBtn")),
                          el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => mutateLocalTodoAction({ action: "delete", id: it.id }, "toastTodoDeleted") }, tr("deleteBtn"))
                        )
                      : null
                  );
                })
              )
            : el("div", { className: "empty-state" }, tr("todoEmpty"))
        )
      );

      if (roadmap.phases && roadmap.phases.length) {
        const taskByNum = new Map((snapshot.tasks || []).map((t) => [t.number, t]));
        host.appendChild(
          el(
            "div",
            { className: "card" },
            el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("roadmapTitle")), el("div", { className: "card-sub mono" }, roadmap.file || "")), el("span", { className: "pill pill-ok num" }, `${roadmap.completed}/${roadmap.total} (${formatPct(roadmap.pct)})`)),
            el(
              "div",
              { className: "milestone-track" },
              roadmap.phases.map((ph, idx) =>
                el(
                  "div",
                  { className: `milestone-node ${(ph.pct || 0) >= 100 ? "milestone-node-done" : ""}` },
                  el("div", { className: "row-between" }, el("span", { className: (ph.pct || 0) >= 100 ? "pill pill-ok" : "pill pill-accent" }, `M${idx + 1}`), el("strong", { className: "mono num" }, formatPct(ph.pct || 0))),
                  el("div", { style: { fontWeight: "600", fontSize: "0.84rem" } }, ph.name),
                  barRow(tr("roadmapItems", { c: ph.completed, t: ph.total }), formatPct(ph.pct || 0), ph.pct || 0, (ph.pct || 0) >= 100 ? "bar-fill-ok" : "bar-fill")
                )
              )
            ),
            el(
              "div",
              { className: "stack" },
              roadmap.phases.map((ph) =>
                el(
                  "details",
                  { className: "q-disclosure", open: (ph.pct || 0) < 100 },
                  el("summary", null, `${ph.name} (${ph.completed}/${ph.total})`),
                  el(
                    "ul",
                    { className: "checklist", style: { marginBlockStart: "0.4rem" } },
                    ph.items.filter((it) => !q || it.title.toLowerCase().includes(q)).map((it) => {
                      const linkedTask = it.issue ? taskByNum.get(it.issue) : null;
                      const isDrifted = linkedTask && Boolean(linkedTask.completed) !== Boolean(it.done);
                      const metaPills = [
                        it.issue
                          ? el("button", { type: "button", className: "todo-ref-chip", onClick: (e) => { e.preventDefault(); e.stopPropagation(); openTaskByNumber(it.issue); } }, `#${it.issue}`)
                          : null,
                        it.owner ? el("span", { className: "pill" }, `@${it.owner}`) : null,
                        it.due ? el("span", { className: "pill mono" }, it.due) : null,
                        it.tag ? el("span", { className: "pill pill-warn" }, it.tag) : null,
                        isDrifted ? el("span", { className: "pill pill-danger" }, "DRIFT") : null,
                      ];
                      if (canEditLocal && roadmap.editable && roadmap.file && it.line) {
                        return el(
                          "li",
                          null,
                          el(
                            "label",
                            { className: "check-item ac-check-row-interactive" },
                            el("input", {
                              type: "checkbox",
                              className: "ac-native-cb",
                              checked: Boolean(it.done),
                              onChange: (e) => toggleLocalCheckbox(roadmap.file, it.line, it.title, Boolean(e.target.checked)),
                            }),
                            el("span", { className: `check-text ${it.done ? "done" : ""}`, style: { flex: "1" } }, it.title),
                            ...metaPills
                          )
                        );
                      }
                      return el("li", { className: "check-item" }, el("span", { className: `check-box ${it.done ? "done" : ""}`, "aria-hidden": "true" }, it.done ? "✓" : ""), el("span", { className: `check-text ${it.done ? "done" : ""}`, style: { flex: "1" } }, it.title), ...metaPills);
                    })
                  )
                )
              )
            )
          )
        );
      }

      const scratchFeats = snapshot.scratchTickets || [];
      if (scratchFeats.length) {
        const totalScratch = scratchFeats.reduce((a, f) => a + (f.total || 0), 0);
        host.appendChild(
          el(
            "div",
            { className: "card stack" },
            el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("scratchTicketsTitle", { n: totalScratch }))),
            ...scratchFeats.map((sf) =>
              el(
                "details",
                { className: "q-disclosure", open: true },
                el("summary", null, `${sf.feature} (${sf.completed}/${sf.total})`),
                el(
                  "div",
                  { className: "stack", style: { marginBlockStart: "0.45rem" } },
                  (sf.tickets || []).map((tk) =>
                    el(
                      "div",
                      { className: "wf-ticket-row" },
                      el("button", { type: "button", className: "inline-link-btn", onClick: () => openDocDetail(tk.path, tk.title) }, tk.title),
                      el(
                        "div",
                        { className: "task-card-meta" },
                        el("span", { className: tk.done ? "pill pill-ok" : "pill" }, tk.status),
                        tk.blockedBy && !/none/i.test(tk.blockedBy) ? el("span", { className: "pill pill-warn" }, `Blocked: ${tk.blockedBy}`) : null
                      )
                    )
                  )
                )
              )
            )
          )
        );
      }
      return;
    }

    // 3D. Sub-view: Wayfinder Frontier, Design Docs & ADRs.
    const wfTotal = (wf.maps || []).reduce((a, m) => a + m.decisionsCount + m.fogCount + m.outOfScopeCount, 0);
    const wfSlices = wfTotal > 0
      ? [
          { name: tr("wfDecided"), count: wf.maps.reduce((a, m) => a + m.decisionsCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.decisionsCount, 0) / wfTotal) * 100), tone: "ok" },
          { name: tr("wfFog"), count: wf.maps.reduce((a, m) => a + m.fogCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.fogCount, 0) / wfTotal) * 100), tone: "violet" },
          { name: tr("wfOos"), count: wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0), pct: Math.round((wf.maps.reduce((a, m) => a + m.outOfScopeCount, 0) / wfTotal) * 100), tone: "warn" },
        ].filter((x) => x.count > 0)
      : [];

    const wfTickets = wf.tickets || [];
    const wfCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("wfTitle"))),
      wfSlices.length ? buildDonutChart(wfSlices, wfTotal, tr("wfNodes"), tr("wfTitle")) : null,
      (wf.maps || []).length
        ? el(
            "div",
            { className: "stack" },
            wf.maps.map((m) =>
              el(
                "div",
                { className: "note-box stack", style: { gap: "0.45rem" } },
                el(
                  "div",
                  { className: "row-between" },
                  el("button", { type: "button", className: "inline-link-btn", style: { fontWeight: "600" }, onClick: () => openTaskByNumber(m.number) }, `#${m.number} ${m.title}`),
                  el("span", { className: "pill pill-violet" }, `${m.decisionsCount} ${tr("wfDecided")} · ${m.fogCount} ${tr("wfFog")}`)
                ),
                m.destination ? el("div", { className: "card-sub" }, m.destination) : null,
                m.subIssues && m.subIssues.total > 0 ? barRow(tr("subIssuesSec", { c: m.subIssues.completed, t: m.subIssues.total }), formatPct(m.subIssues.pct), m.subIssues.pct || 0, "bar-fill-violet") : null,
                m.decisions && m.decisions.length
                  ? el(
                      "details",
                      { className: "q-disclosure" },
                      el("summary", null, tr("wfDecisionsList", { n: m.decisions.length })),
                      el("ul", { className: "checklist", style: { marginBlockStart: "0.35rem" } }, m.decisions.map((dec) => el("li", { className: "check-item" }, dec)))
                    )
                  : null,
                m.fog && m.fog.length
                  ? el(
                      "details",
                      { className: "q-disclosure" },
                      el("summary", null, tr("wfFogList", { n: m.fog.length })),
                      el("ul", { className: "checklist", style: { marginBlockStart: "0.35rem" } }, m.fog.map((fg) => el("li", { className: "check-item" }, fg)))
                    )
                  : null
              )
            )
          )
        : el("div", { className: "card-sub" }, tr("wfEmpty")),
      wfTickets.length
        ? el(
            "div",
            { className: "stack" },
            el("div", { className: "detail-section-title" }, tr("wfTicketsTitle", { n: wfTickets.length })),
            wfTickets.map((tk) =>
              el(
                "div",
                { className: "wf-ticket-row" },
                el(
                  "div",
                  { className: "task-card-meta", style: { flex: "1", minInlineSize: "0" } },
                  el("span", { className: tk.mode === "AFK" ? "pill pill-info" : "pill pill-violet" }, `${tk.type} · ${tk.mode || (tk.type === "research" ? "AFK" : "HITL")}`),
                  el("button", { type: "button", className: "inline-link-btn", onClick: () => openTaskByNumber(tk.number) }, `#${tk.number} ${tk.title}`)
                ),
                el(
                  "div",
                  { className: "task-card-meta" },
                  tk.isBlocked ? el("span", { className: "pill pill-danger" }, tr("wfBlockedTag")) : null,
                  tk.isFrontier ? el("span", { className: "pill pill-ok" }, tr("wfFrontierTag")) : null,
                  tk.claimed ? el("span", { className: "pill" }, `${tr("wfClaimedTag")} @${(tk.assignees || [])[0] || ""}`) : null
                )
              )
            )
          )
        : null
    );

    const allDesigns = specs.designs || [];
    const filteredDesigns = q
      ? allDesigns.filter((d) => `${d.title} ${d.path}`.toLowerCase().includes(q))
      : allDesigns;
    const designsCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("designsTitle", { n: filteredDesigns.length }))),
      filteredDesigns.length
        ? el(
            "div",
            { className: "stack adr-list" },
            filteredDesigns.map((des) =>
              el(
                "div",
                { className: "check-item row-between" },
                el(
                  "div",
                  { style: { flex: "1", minInlineSize: "0" } },
                  canEditLocal
                    ? el("button", { type: "button", className: "inline-link-btn", onClick: () => openDocDetail(des.path, des.title) }, des.title)
                    : el("div", null, des.title),
                  el("div", { className: "card-sub mono" }, `${des.path} · ${tr("linesUnit", { n: des.lines, m: des.maxLines })}`)
                ),
                el(
                  "div",
                  { className: "task-card-meta" },
                  des.overMaxLines ? el("span", { className: "pill pill-danger" }, tr("overLimitWarn", { n: des.lines, m: des.maxLines })) : null,
                  el("span", { className: des.linkedFromReq ? "pill pill-ok" : "pill pill-warn" }, des.linkedFromReq ? tr("linked") : tr("designsOrphan"))
                )
              )
            )
          )
        : el("div", { className: "card-sub" }, tr("designsEmpty"))
    );

    const allAdrs = specs.adrs || [];
    const filteredAdrs = q
      ? allAdrs.filter((adr) => `${adr.title} ${adr.path} ${adr.status}`.toLowerCase().includes(q))
      : allAdrs;
    const adrCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("adrTitle", { n: filteredAdrs.length }))),
      filteredAdrs.length
        ? el(
            "div",
            { className: "stack adr-list" },
            filteredAdrs.map((adr) =>
              el(
                "div",
                { className: "check-item row-between" },
                el(
                  "div",
                  { style: { flex: "1", minInlineSize: "0" } },
                  canEditLocal
                    ? el("button", { type: "button", className: "inline-link-btn", onClick: () => openDocDetail(adr.path, adr.title) }, adr.title)
                    : el("div", null, adr.title),
                  el("div", { className: "card-sub mono" }, adr.path)
                ),
                el("span", { className: "pill pill-ok" }, adr.status)
              )
            )
          )
        : el("div", { className: "card-sub" }, tr("adrEmpty"))
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col two-col-even" }, wfCard, designsCard)));
    host.appendChild(adrCard);
  }

  function sortedUnique(arr) {
    return Array.from(new Set((arr || []).filter(Boolean))).sort((a, b) => String(a).localeCompare(String(b)));
  }

  /* ---- Tab 5: Workspace, Autopilot, Trails & Evidence ---- */
  function renderWorkspace() {
    const host = document.getElementById("panel-workspace-inner");
    if (!host) return;
    clearNode(host);

    const ws = snapshot.workspace || {};
    const worktrees = ws.worktrees || [];
    const removableCount = worktrees.filter((w) => w.status === "REMOVABLE").length;
    const runs = ws.autopilotRuns || [];
    const trails = ws.standaloneTrails || [];
    const ev = ws.evidence || {};

    const sweepAction = runtime.mode === "live"
      ? el("button", { type: "button", className: "btn btn-sm btn-primary", disabled: removableCount === 0 || state.busy, onClick: openSweepDialog }, tr("sweepBtn", { n: removableCount }))
      : el("button", { type: "button", className: "btn btn-sm", onClick: () => copyCommand("qstack worktree sweep --apply", "CLI") }, tr("copySweepCli"));

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("wtTitle", { n: worktrees.length })), el("div", { className: "card-sub" }, tr("wtSub"))), sweepAction),
        worktrees.length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "wt-table-cap" },
              el(
                "table",
                {
                  className: "data-table",
                  style: {
                    "--label-2": JSON.stringify(tr("colStatus")),
                    "--label-3": JSON.stringify(tr("colIssue")),
                    "--label-4": JSON.stringify(tr("colMerged")),
                    "--label-5": JSON.stringify(tr("colDirtyAhead")),
                    "--label-6": JSON.stringify(tr("colNotes")),
                  },
                },
                el("caption", { id: "wt-table-cap" }, tr("wtCap")),
                el("thead", null, el("tr", null, el("th", { scope: "col" }, tr("colBranchPath")), el("th", { scope: "col" }, tr("colStatus")), el("th", { scope: "col" }, tr("colIssue")), el("th", { scope: "col" }, tr("colMerged")), el("th", { scope: "col" }, tr("colDirtyAhead")), el("th", { scope: "col" }, tr("colNotes")))),
                el("tbody", null, worktrees.map((w) => el("tr", null, el("th", { scope: "row" }, el("div", { className: "mono" }, w.label), el("div", { className: "card-sub mono" }, w.path)), el("td", null, pillForWorktreeStatus(w.status)), el("td", null, w.issueNumber ? el("button", { type: "button", className: "todo-ref-chip", onClick: () => openTaskByNumber(w.issueNumber) }, `#${w.issueNumber}`) : "—"), el("td", null, w.merged ? el("span", { className: "pill pill-ok" }, "Yes") : "No"), el("td", { className: "mono num" }, `dirty=${w.dirty} · ahead=${w.ahead === null || w.ahead === undefined ? "?" : w.ahead}`), el("td", null, (w.reasons || []).join("; ") || tr("safeToRemove")))))
              )
            )
          : el("div", { className: "empty-state" }, tr("wtEmpty"))
      )
    );

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("apTitle", { n: runs.length }))),
        runs.length
          ? el(
              "div",
              { className: "stack" },
              runs.map((r) => {
                const c = r.counters || {};
                const lim = r.limits || {};
                return el(
                  "div",
                  { className: "card", style: { background: "var(--surface-subtle)", boxShadow: "none" } },
                  el("div", { className: "row-between" }, el("div", null, el("strong", { className: "mono" }, r.id), r.issue ? el("button", { type: "button", className: "todo-ref-chip", style: { marginInlineStart: "0.45rem" }, onClick: () => openTaskByNumber(r.issue) }, `#${r.issue}`) : null), el("div", { className: "task-card-meta" }, pillForAutopilotStatus(r.status), r.trailOk === true ? el("span", { className: "pill pill-ok" }, `Trail OK (${r.trailTotalRows})`) : r.trailOk === false ? el("span", { className: "pill pill-danger" }, "Trail Check Failed") : null)),
                  el("div", { style: { marginBlock: "0.4rem", fontWeight: "600", fontSize: "0.86rem" } }, r.goal),
                  el("div", { className: "card-sub", style: { marginBlockEnd: "0.55rem" } }, `Exit Predicate: ${r.predicate}`),
                  el("div", { className: "two-col two-col-even" }, barRow(tr("apIterations"), `${c.iterations || 0}/${lim.maxIterations || 0}`, r.iterPct, "bar-fill"), barRow(tr("apBudget"), `${r.elapsedMinutes || 0}m / ${lim.budgetMinutes || 0}m`, r.budgetPct, r.budgetPct >= 85 ? "bar-fill-warn" : "bar-fill-info")),
                  r.trailRows && r.trailRows.length
                    ? el(
                        "details",
                        { style: { marginBlockStart: "0.6rem" } },
                        el("summary", { style: { cursor: "pointer", fontSize: "0.8rem", fontWeight: "600" } }, tr("apInspectTrail", { n: r.trailRows.length })),
                        el(
                          "div",
                          { className: "table-wrapper", tabindex: "0", role: "region", "aria-label": `${r.id} trail`, style: { marginBlockStart: "0.45rem" } },
                          el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colPhase")), "--label-3": JSON.stringify(tr("colDecision")), "--label-4": JSON.stringify(tr("colEvidence")), "--label-5": JSON.stringify(tr("colResult")) } }, el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colPhase")), el("th", null, tr("colDecision")), el("th", null, tr("colEvidence")), el("th", null, tr("colResult")))), el("tbody", null, r.trailRows.map((row) => el("tr", null, el("th", { className: "mono" }, formatTime(row.ts)), el("td", null, el("span", { className: "pill" }, row.phase)), el("td", null, row.decision), el("td", { className: "mono" }, row.evidence), el("td", null, row.result)))))
                        )
                      )
                    : null
                );
              })
            )
          : el("div", { className: "empty-state" }, el("div", null, tr("apEmptyPre"), el("code", null, "qstack autopilot start"), tr("apEmptyPost")))
      )
    );

    const hc = ev.headCheck;
    const headBadges = [];
    if (hc) {
      headBadges.push(el("span", { className: hc.ok ? "pill pill-ok" : "pill pill-danger" }, hc.ok ? tr("evVerified", { s: hc.sha.slice(0, 8) }) : tr("evMissing", { s: hc.sha.slice(0, 8) })));
      for (const k of hc.required || []) {
        const matched = (hc.matchedBy || {})[k];
        const failed = (hc.failed || []).includes(k);
        const missing = (hc.missing || []).includes(k);
        headBadges.push(el("span", { className: missing || failed ? "pill pill-danger" : "pill pill-ok" }, missing ? `${k}: missing` : failed ? `${k}: failed` : `${k}: ${matched}`));
      }
    }

    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("evTitle", { n: ev.total || 0 })), el("div", { className: "task-card-meta" }, headBadges)),
        (ev.recent || []).length
          ? el(
              "div",
              { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "ev-table-cap" },
              el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colCommit")), "--label-3": JSON.stringify(tr("colKind")), "--label-4": JSON.stringify(tr("colStatus")), "--label-5": JSON.stringify(tr("colSummary")) } }, el("caption", { id: "ev-table-cap" }, tr("evCap")), el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colCommit")), el("th", null, tr("colKind")), el("th", null, tr("colStatus")), el("th", null, tr("colSummary")))), el("tbody", null, ev.recent.slice(0, 25).map((rec) => el("tr", null, el("th", { className: "mono" }, formatTime(rec.ts)), el("td", { className: "mono" }, String(rec.sha || "").slice(0, 10)), el("td", null, el("span", { className: "pill" }, rec.kind)), el("td", null, el("span", { className: rec.status === "pass" ? "pill pill-ok" : "pill pill-danger" }, rec.status)), el("td", null, rec.summary)))))
            )
          : el("div", { className: "empty-state" }, el("div", null, tr("evEmptyPre"), el("code", null, "qstack evidence record --kind test|review ..."), tr("evEmptyPost")))
      )
    );

    if (trails.length) {
      host.appendChild(
        el("div", { className: "card stack" }, el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("standaloneTrailsTitle", { n: trails.length }))), trails.map((item) => el("div", { className: "check-item row-between" }, el("div", null, el("strong", null, item.label), el("div", { className: "card-sub mono" }, item.path)), el("span", { className: item.ok ? "pill pill-ok" : "pill pill-warn" }, `${item.totalRows} rows`))))
      );
    }
  }

  /* ---- Tab 6: Delivery Metrics ---- */
  function renderMetrics() {
    const host = document.getElementById("panel-metrics-inner");
    if (!host) return;
    clearNode(host);

    const m = snapshot.metrics || {};
    const st = m.stats || {};
    const mw = st.mergeWatch || {};
    const ev = st.evidence || {};
    const ap = st.autopilot || {};
    const trStat = st.trials || {};

    host.appendChild(
      el(
        "section",
        { className: "metrics-strip-wrap" },
        el(
          "div",
          { className: "metrics-strip" },
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("eventsTitle", { d: st.days || 30 })), el("div", { className: "metric-value" }, String(st.totalEvents || 0)), el("div", { className: "metric-sub mono" }, st.repo || "all")),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("doneStarted")), el("div", { className: "metric-value" }, `${(st.tasks && st.tasks.completed) || 0} / ${(st.tasks && st.tasks.started) || 0}`), el("div", { className: "metric-sub" }, tr("boardSyncs", { n: (st.boardSync && st.boardSync.synced) || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("mergeWatch")), el("div", { className: "metric-value" }, `${mw.merged || 0}`), el("div", { className: "metric-sub" }, tr("heldFailed", { h: mw.held || 0, f: mw.failed || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, tr("apDone")), el("div", { className: "metric-value" }, `${ap.completed || 0}`), el("div", { className: "metric-sub" }, tr("ticksBreakers", { t: ap.ticks || 0, b: ap.breakers || 0 }))),
          el("div", { className: "metric-cell" }, el("div", { className: "metric-label" }, "Arena / Swarm"), el("div", { className: "metric-value" }, String(trStat.total || 0)), el("div", { className: "metric-sub" }, Object.entries(trStat.bySkill || {}).map(([k, v]) => `${k}=${v}`).join(", ") || tr("noTrials")))
        )
      )
    );

    const chartCard = el(
      "div",
      { className: "card" },
      el("div", { className: "card-header" }, el("div", { className: "card-title-group" }, el("h2", { className: "card-title" }, tr("dailyTitle")), el("div", { className: "card-sub" }, tr("dailySub")))),
      buildDailyChart(m.dailyActivity),
      (m.dailyActivity || []).length
        ? el(
            "div",
            { className: "legend-row", style: { marginBlockStart: "0.55rem" } },
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--ok)" } }), tr("dailyLegendMerged")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--warn)" } }), tr("dailyLegendHeld")),
            el("span", { className: "legend-item" }, el("span", { className: "legend-dot", style: { background: "var(--accent)" } }), tr("dailyLegendOther"))
          )
        : null
    );

    const mwTot = (mw.merged || 0) + (mw.held || 0) + (mw.failed || 0);
    const mwSlices = mwTot > 0
      ? [
          { name: "Merged", count: mw.merged || 0, pct: Math.round(((mw.merged || 0) / mwTot) * 100), tone: "ok" },
          { name: "Held", count: mw.held || 0, pct: Math.round(((mw.held || 0) / mwTot) * 100), tone: "warn" },
          { name: "Failed", count: mw.failed || 0, pct: Math.round(((mw.failed || 0) / mwTot) * 100), tone: "danger" },
        ].filter((x) => x.count > 0)
      : [];

    const reasons = mw.topReasons || [];
    const reasonsCard = el(
      "div",
      { className: "card stack" },
      el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("mwHoldTitle"))),
      mwSlices.length ? buildDonutChart(mwSlices, mwTot, tr("mwChecks"), tr("mwHoldTitle")) : null,
      reasons.length
        ? el("div", { className: "stack" }, reasons.map(([reason, count]) => barRow(reason, `${count}x`, Math.min(100, Math.round((count / Math.max(1, mw.total || count)) * 100)), "bar-fill-warn")))
        : el("div", { className: "card-sub" }, tr("noHolds")),
      Object.keys(ev.byKind || {}).length ? el("div", { className: "task-card-meta" }, Object.entries(ev.byKind).map(([k, v]) => el("span", { className: "pill" }, `${k}: ${v}`))) : null
    );

    host.appendChild(el("section", { className: "two-col-container" }, el("div", { className: "two-col" }, chartCard, reasonsCard)));

    const recentEv = m.recentEvents || [];
    host.appendChild(
      el(
        "div",
        { className: "card stack" },
        el("div", { className: "card-header" }, el("h2", { className: "card-title" }, tr("recentEvTitle", { n: recentEv.length }))),
        recentEv.length
          ? el("div", { className: "table-wrapper", tabindex: "0", role: "region", "aria-labelledby": "events-table-cap" }, el("table", { className: "data-table", style: { "--label-2": JSON.stringify(tr("colEvent")), "--label-3": JSON.stringify(tr("colPayload")) } }, el("caption", { id: "events-table-cap" }, tr("recentEvCap")), el("thead", null, el("tr", null, el("th", null, tr("colTime")), el("th", null, tr("colEvent")), el("th", null, tr("colPayload")))), el("tbody", null, recentEv.map((e) => el("tr", null, el("th", { className: "mono" }, formatTime(e.ts)), el("td", null, el("span", { className: "pill" }, e.event)), el("td", { className: "mono" }, JSON.stringify(e.data || {})))))))
          : el("div", { className: "empty-state" }, tr("recentEvEmpty"))
      )
    );
  }

  /* ---- Global Search Results Dropdown ---- */
  let searchFlatActions = [];
  let suppressNextSearchFocus = false;

  function syncSearchClearButton() {
    const clearBtn = document.getElementById("search-clear-btn");
    if (!clearBtn) return;
    clearBtn.hidden = !state.search.trim();
    clearBtn.setAttribute("aria-label", tr("searchClear"));
  }

  function closeSearchResults() {
    state.searchOpen = false;
    state.searchActiveIdx = -1;
    searchFlatActions = [];
    const box = document.getElementById("search-results");
    const input = document.getElementById("global-search");
    if (box) {
      box.hidden = true;
      clearNode(box);
    }
    if (input) {
      input.setAttribute("aria-expanded", "false");
      input.removeAttribute("aria-activedescendant");
    }
  }

  function collectGlobalSearchMatches(rawQuery) {
    const q = String(rawQuery || "").trim().toLowerCase();
    if (!q) return { issues: [], specs: [], adrs: [], worktrees: [] };

    const issues = (snapshot.tasks || []).filter((t) => {
      const hay = [`#${t.number}`, t.title, t.boardStatus, t.sprint || "", (t.assignees || []).join(" "), (t.labels || []).map((l) => l.name).join(" "), t.reqDoc ? `${t.reqDoc.id} ${t.reqDoc.path}` : ""].join(" ").toLowerCase();
      return hay.includes(q);
    });
    const specs = ((snapshot.specs && snapshot.specs.requirements) || []).filter((r) =>
      `${r.id} ${r.title} ${r.path} ${r.area} ${r.status}`.toLowerCase().includes(q)
    );
    const adrs = ((snapshot.specs && snapshot.specs.adrs) || []).filter((a) =>
      `${a.title} ${a.path} ${a.status}`.toLowerCase().includes(q)
    );
    const worktrees = ((snapshot.workspace && snapshot.workspace.worktrees) || []).filter((w) =>
      `${w.label} ${w.branch || ""} ${w.path} ${w.status} ${w.issueNumber ? `#${w.issueNumber}` : ""}`.toLowerCase().includes(q)
    );
    return { issues, specs, adrs, worktrees };
  }

  function updateSearchActiveOption() {
    const box = document.getElementById("search-results");
    const input = document.getElementById("global-search");
    if (!box) return;
    const opts = Array.from(box.querySelectorAll('[role="option"]'));
    opts.forEach((opt, idx) => {
      const active = idx === state.searchActiveIdx;
      opt.classList.toggle("is-active", active);
      opt.setAttribute("aria-selected", active ? "true" : "false");
      if (active) {
        opt.scrollIntoView({ block: "nearest" });
        if (input && opt.id) input.setAttribute("aria-activedescendant", opt.id);
      }
    });
    if (input && (state.searchActiveIdx < 0 || state.searchActiveIdx >= opts.length)) {
      input.removeAttribute("aria-activedescendant");
    }
  }

  function renderSearchResults(forceOpen) {
    const box = document.getElementById("search-results");
    const input = document.getElementById("global-search");
    if (!box || !input) return;
    syncSearchClearButton();

    const q = state.search.trim();
    if (!q) {
      closeSearchResults();
      return;
    }
    if (!forceOpen && !state.searchOpen) return;

    state.searchOpen = true;
    clearNode(box);
    searchFlatActions = [];

    const matches = collectGlobalSearchMatches(q);
    const addOption = (idPrefix, contentNodes, onSelect) => {
      const idx = searchFlatActions.length;
      const optId = `search-opt-${idPrefix}-${idx}`;
      searchFlatActions.push(onSelect);
      return el(
        "button",
        {
          type: "button",
          id: optId,
          role: "option",
          "aria-selected": "false",
          className: "search-result-item",
          onMouseEnter: () => {
            state.searchActiveIdx = idx;
            updateSearchActiveOption();
          },
          onClick: () => {
            suppressNextSearchFocus = true;
            closeSearchResults();
            onSelect();
          },
        },
        ...contentNodes
      );
    };

    if (matches.issues.length) {
      box.appendChild(el("div", { className: "search-group-label" }, el("span", null, tr("searchGroupIssues", { n: matches.issues.length }))));
      for (const task of matches.issues.slice(0, 6)) {
        box.appendChild(
          addOption(
            "issue",
            [
              statusIcon(task.bucket),
              el("span", { className: "mono", style: { color: "var(--text-muted)", flex: "none" } }, `#${task.number}`),
              el("div", { className: "search-result-main" }, el("span", { className: "search-result-title" }, task.title), task.sprint ? el("span", { className: "search-result-sub" }, task.sprint) : null),
              pillForStatus(task.boardStatus, task.completed),
            ],
            () => openTaskDetail(task)
          )
        );
      }
    }

    if (matches.specs.length) {
      box.appendChild(el("div", { className: "search-group-label" }, el("span", null, tr("searchGroupSpecs", { n: matches.specs.length }))));
      for (const req of matches.specs.slice(0, 6)) {
        box.appendChild(
          addOption(
            "spec",
            [
              el("span", { className: "pill pill-violet" }, req.id),
              el("div", { className: "search-result-main" }, el("span", { className: "search-result-title" }, req.title), el("span", { className: "search-result-sub mono" }, req.path)),
              req.status === "completed" ? el("span", { className: "pill pill-ok" }, tr("specsDone")) : req.status === "in_progress" ? el("span", { className: "pill pill-warn" }, tr("inProgress")) : el("span", { className: "pill" }, tr("planned")),
            ],
            () => openSpecDetail(req)
          )
        );
      }
    }

    if (matches.adrs.length) {
      box.appendChild(el("div", { className: "search-group-label" }, el("span", null, tr("searchGroupAdrs", { n: matches.adrs.length }))));
      for (const adr of matches.adrs.slice(0, 4)) {
        box.appendChild(
          addOption(
            "adr",
            [
              el("span", { className: "pill" }, "ADR"),
              el("div", { className: "search-result-main" }, el("span", { className: "search-result-title" }, adr.title), el("span", { className: "search-result-sub mono" }, adr.path)),
              el("span", { className: "pill pill-ok" }, adr.status),
            ],
            () => {
              selectTab("specs", false);
            }
          )
        );
      }
    }

    if (matches.worktrees.length) {
      box.appendChild(el("div", { className: "search-group-label" }, el("span", null, tr("searchGroupWorktrees", { n: matches.worktrees.length }))));
      for (const wt of matches.worktrees.slice(0, 4)) {
        box.appendChild(
          addOption(
            "wt",
            [
              pillForWorktreeStatus(wt.status),
              el("div", { className: "search-result-main" }, el("span", { className: "search-result-title mono" }, wt.label), el("span", { className: "search-result-sub mono" }, wt.path)),
            ],
            () => {
              selectTab("workspace", false);
            }
          )
        );
      }
    }

    if (!searchFlatActions.length) {
      box.appendChild(el("div", { className: "search-empty" }, tr("searchEmpty")));
    } else {
      const jumpButtons = [];
      if (matches.issues.length) {
        jumpButtons.push(
          el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => selectTab("board", false) }, tr("searchJumpBoard", { n: matches.issues.length }))
        );
      }
      if (matches.specs.length || matches.adrs.length) {
        jumpButtons.push(
          el("button", { type: "button", className: "btn btn-sm btn-ghost", onClick: () => selectTab("specs", false) }, tr("searchJumpSpecs", { n: matches.specs.length + matches.adrs.length }))
        );
      }
      box.appendChild(
        el(
          "div",
          { className: "search-results-foot" },
          el("span", null, tr("searchNavHint")),
          jumpButtons.length ? el("div", { className: "filter-group" }, ...jumpButtons) : null
        )
      );
    }

    state.searchActiveIdx = searchFlatActions.length ? 0 : -1;
    box.hidden = false;
    input.setAttribute("aria-expanded", "true");
    updateSearchActiveOption();
  }

  function renderAll() {
    renderChrome();
    renderOverview();
    renderTimeline();
    renderBoard();
    renderSpecs();
    renderWorkspace();
    renderMetrics();
    syncSearchClearButton();
    if (state.searchOpen && state.search.trim()) renderSearchResults(true);
  }

  function initControls() {
    const searchWrap = document.getElementById("search-wrap");
    const searchInput = document.getElementById("global-search");
    const searchClearBtn = document.getElementById("search-clear-btn");
    if (searchInput) {
      const applySearch = (openDropdown) => {
        state.search = searchInput.value || "";
        renderTimeline();
        renderBoard();
        renderSpecs();
        if (openDropdown && state.search.trim()) renderSearchResults(true);
        else {
          syncSearchClearButton();
          if (!state.search.trim()) closeSearchResults();
        }
      };
      searchInput.addEventListener("input", () => {
        suppressNextSearchFocus = false;
        applySearch(true);
      });
      searchInput.addEventListener("pointerdown", () => {
        suppressNextSearchFocus = false;
      });
      searchInput.addEventListener("focus", () => {
        if (suppressNextSearchFocus) {
          suppressNextSearchFocus = false;
          return;
        }
        if (state.search.trim()) renderSearchResults(true);
      });
      searchInput.addEventListener("keydown", (e) => {
        if (e.key === "ArrowDown" && state.search.trim()) {
          e.preventDefault();
          if (!state.searchOpen) renderSearchResults(true);
          else if (searchFlatActions.length) {
            state.searchActiveIdx = (state.searchActiveIdx + 1) % searchFlatActions.length;
            updateSearchActiveOption();
          }
          return;
        }
        if (e.key === "ArrowUp" && state.search.trim()) {
          e.preventDefault();
          if (!state.searchOpen) renderSearchResults(true);
          else if (searchFlatActions.length) {
            state.searchActiveIdx = (state.searchActiveIdx - 1 + searchFlatActions.length) % searchFlatActions.length;
            updateSearchActiveOption();
          }
          return;
        }
        if (e.key === "Enter" && state.search.trim()) {
          e.preventDefault();
          e.stopPropagation();
          if (!state.searchOpen) renderSearchResults(true);
          if (searchFlatActions.length) {
            const idx = state.searchActiveIdx >= 0 ? state.searchActiveIdx : 0;
            const action = searchFlatActions[idx];
            suppressNextSearchFocus = true;
            closeSearchResults();
            if (action) setTimeout(action, 0);
          }
          return;
        }
        if (e.key === "Escape") {
          if (state.searchOpen) {
            e.preventDefault();
            closeSearchResults();
          } else if (state.search) {
            e.preventDefault();
            searchInput.value = "";
            applySearch(false);
          }
        }
      });
      if (searchClearBtn) {
        searchClearBtn.addEventListener("click", () => {
          searchInput.value = "";
          applySearch(false);
          searchInput.focus();
        });
      }
      document.addEventListener("pointerdown", (e) => {
        if (state.searchOpen && searchWrap && !searchWrap.contains(e.target)) {
          closeSearchResults();
        }
      });
      document.addEventListener("keydown", (e) => {
        const isMetaK = (e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k";
        const isSlash = e.key === "/" && !/INPUT|TEXTAREA|SELECT/.test((document.activeElement && document.activeElement.tagName) || "");
        if ((isMetaK || isSlash) && !document.querySelector("dialog[open]")) {
          e.preventDefault();
          suppressNextSearchFocus = false;
          searchInput.focus();
          searchInput.select();
          if (state.search.trim()) renderSearchResults(true);
        }
      });
    }

    const refreshBtn = document.getElementById("refresh-btn");
    if (refreshBtn) refreshBtn.addEventListener("click", () => refreshLive(false));

    const exportBtn = document.getElementById("export-btn");
    if (exportBtn) exportBtn.addEventListener("click", exportStaticHtml);

    const sampleBtn = document.getElementById("sample-toggle-btn");
    if (sampleBtn) sampleBtn.addEventListener("click", () => toggleSampleMode());

    const langBtn = document.getElementById("lang-toggle-btn");
    if (langBtn) langBtn.addEventListener("click", () => setLanguage(state.lang === "en" ? "zh" : "en", false));

    const warnBtn = document.getElementById("warnings-btn");
    if (warnBtn) warnBtn.addEventListener("click", openWarningsInspector);
  }

  initThemeToggle();
  initDialogFallbacks();
  initFormValidationSync();
  initTabs();
  initControls();
  renderAll();
  restoreStateFromHash();
  window.addEventListener("hashchange", restoreStateFromHash);
})();
