import asyncio
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .countries import seed_countries
from .database import Base, SessionLocal, engine
from .models import Event, EventIssue, EventOrganization, EventSource, Movement, Organization, PolicyResponse, Source, SurveyIndicator, Transmission


async def init_db() -> None:
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)


async def seed_database(session: AsyncSession) -> None:
    existing = await session.scalar(select(func.count(Event.id)))
    if existing:
        return

    source_data = [
        {
            "key": "mfol",
            "url": "https://marchforourlives.org/impact/",
            "title": "March For Our Lives: Impact",
            "publisher": "March For Our Lives",
            "source_type": "organization",
            "published_at": None,
            "notes": "组织自述，用于核验发起者、日期和青年主导属性。",
        },
        {
            "key": "sunrise",
            "url": "https://www.sunrisemovement.org/past-action/sep-global-climate-strike/",
            "title": "September 20, 2019 — Global Climate Strike",
            "publisher": "Sunrise Movement",
            "source_type": "organization",
            "published_at": date(2020, 9, 15),
        },
        {
            "key": "berlin",
            "url": "https://www.mpiwg-berlin.mpg.de/news/mpiwg-join-climate-strike-september-20-2019",
            "title": "MPIWG to Join Climate Strike on September 20, 2019",
            "publisher": "Max Planck Institute for the History of Science",
            "source_type": "institution",
            "published_at": date(2019, 9, 15),
        },
        {
            "key": "uk-parliament",
            "url": "https://edm.parliament.uk/early-day-motion/53271",
            "title": "Supporting Climate Strikes on 20 September 2019 (No. 2)",
            "publisher": "UK Parliament",
            "source_type": "official",
            "published_at": date(2019, 9, 20),
            "notes": "页面注明该动议随后撤回，政策状态据此编码。",
        },
        {
            "key": "columbia",
            "url": "https://www.columbiaspectator.com/news/2024/05/02/timeline-the-gaza-solidarity-encampment/",
            "title": "Timeline: The Gaza Solidarity Encampment",
            "publisher": "Columbia Daily Spectator",
            "source_type": "campus_media",
            "published_at": date(2024, 5, 2),
        },
        {
            "key": "ap-global",
            "url": "https://www.adn.com/nation-world/2019/09/20/young-protesters-around-globe-demand-climate-change-action/",
            "title": "I want a future: Young protesters around globe demand climate change action",
            "publisher": "Associated Press / Anchorage Daily News",
            "source_type": "news",
            "published_at": date(2019, 9, 20),
            "notes": "事后报道用于核验柏林、伦敦地方行动确实发生；各地组织角色和和平属性仍需独立材料。",
        },
        {
            "key": "ap-ny",
            "url": "https://apnews.com/article/6b131d56bf0e469f9be8a2fc8af74ebf",
            "title": "Q&A: Climate activist Greta Thunberg on global strikes",
            "publisher": "Associated Press",
            "source_type": "news",
            "published_at": date(2019, 9, 20),
            "notes": "记录Greta Thunberg参加2019年9月20日纽约气候罢工。",
        },
        {
            "key": "abc-ny",
            "url": "https://abcnews.go.com/US/thousands-young-activists-challenging-lawmakers-act-global-climate/story?id=65716650",
            "title": "Thousands of young activists challenging lawmakers to act in Global Climate Strike",
            "publisher": "ABC News",
            "source_type": "news",
            "published_at": date(2019, 9, 21),
            "notes": "报道纽约游行主要组织者之一为19岁，用于青年领导权判定。",
        },
        {
            "key": "fff",
            "url": "https://fridaysforfuture.org/",
            "title": "Fridays for Future",
            "publisher": "Fridays for Future",
            "source_type": "organization",
            "published_at": None,
            "notes": "组织官网，用于组织名称、跨国运动属性和官网链接。",
        },
        {
            "key": "circle",
            "url": "https://circle.tufts.edu/latest-research/new-data-nearly-half-youth-voted-2024",
            "title": "The Youth Vote in 2024",
            "publisher": "CIRCLE, Tufts University",
            "source_type": "survey_analysis",
            "published_at": date(2025, 4, 14),
            "dataset_version": "2024 election final turnout estimate, April 2025",
            "notes": "47%为CIRCLE基于多项数据形成的18—29岁青年投票率估计，并非单一问卷原始比例。",
        },
    ]
    sources = {}
    for item in source_data:
        source = Source(**{key: value for key, value in item.items() if key != "key"})
        sources[item["key"]] = source
    session.add_all(sources.values())

    mfol = Movement(
        slug="march-for-our-lives",
        name_zh="为生命游行",
        name_original="March For Our Lives",
        summary="由美国学生发起的枪支安全运动，重点跟踪青年组织、校园行动和政策回应。",
        start_date=date(2018, 2, 14),
        status="ongoing",
        status_as_of=date(2026, 12, 16),
        source=sources["mfol"],
    )
    climate = Movement(
        slug="global-climate-strike-2019",
        name_zh="2019年全球气候罢工",
        name_original="Global Climate Strike 2019",
        summary="Fridays for Future 等组织参与的跨国气候动员波次，跟踪主要城市行动及跨国联动。",
        start_date=date(2019, 9, 20),
        end_date=date(2019, 9, 27),
        status="completed",
        status_as_of=date(2019, 9, 27),
        source=sources["fff"],
    )
    campus = Movement(
        slug="campus-gaza-solidarity-2024",
        name_zh="2024年校园加沙声援行动",
        name_original="2024 Campus Gaza Solidarity Protests",
        summary="高校学生围绕加沙战争和高校投资政策展开的校园行动，跟踪营地、停课与校方回应。",
        start_date=date(2024, 4, 17),
        status="historical_wave",
        status_as_of=date(2024, 5, 2),
        source=sources["columbia"],
    )
    session.add_all([mfol, climate, campus])
    await session.flush()

    organizations = [
        Organization(
            slug="march-for-our-lives",
            name="March For Our Lives",
            name_zh="为生命游行",
            country_code="US",
            org_type="youth_movement",
            founded_year=2018,
            ideology="枪支安全",
            website="https://marchforourlives.org/",
            description="由帕克兰校园枪击事件幸存学生参与发起的青年主导组织。",
            source=sources["mfol"],
        ),
        Organization(
            slug="sunrise-movement",
            name="Sunrise Movement",
            name_zh="日出运动",
            country_code="US",
            org_type="climate_movement",
            founded_year=2017,
            ideology="气候正义",
            website="https://www.sunrisemovement.org/",
            description="美国气候行动组织，参与2019年全球气候罢工。",
            source=sources["sunrise"],
        ),
        Organization(
            slug="fridays-for-future",
            name="Fridays for Future",
            name_zh="未来星期五",
            country_code="SE",
            org_type="transnational_youth_network",
            founded_year=2018,
            ideology="气候正义",
            website="https://fridaysforfuture.org/",
            description="以青年气候罢课行动形成的跨国运动网络。",
            source=sources["fff"],
        ),
        Organization(
            slug="columbia-student-protesters",
            name="Columbia student Gaza solidarity organizers",
            name_zh="哥伦比亚大学加沙声援学生组织者",
            country_code="US",
            org_type="collective_actor",
            founded_year=2024,
            ideology="巴勒斯坦声援",
            website=None,
            description="校园学生行动者的集合性记录，仅收录组织公开信息。",
            source=sources["columbia"],
        ),
    ]
    session.add_all(organizations)
    await session.flush()

    events = [
        Event(
            slug="march-for-our-lives-washington-2018",
            title_zh="为生命游行华盛顿集会",
            title_original="March For Our Lives, Washington, D.C.",
            summary="学生在华盛顿组织枪支安全集会，组织方同时记录全球姊妹游行。",
            event_date=date(2018, 3, 24),
            country_code="US", country_name="美国", region="District of Columbia", city="Washington, D.C.",
            venue="Washington, D.C.", latitude=38.9072, longitude=-77.0369,
            event_type="march", issues=["枪支安全", "校园安全"], demands=["强化枪支安全立法"],
            youth_grade="Y1", youth_leadership="confirmed", youth_participant_share="present_unknown", youth_age_definition="组织方学生与青年口径；未报告15—29岁比例", youth_evidence="组织方明确记载由学生幸存者组织，并将该活动描述为青年主导。",
            participant_min=None, participant_max=None, participant_estimate=None,
            participant_note="参与人数缺少统一口径复核，保留为空。",
            peaceful=True, arrests=None, injuries=None, review_status="reviewed", confidence=0.95,
            movement=mfol, source=sources["mfol"],
        ),
        Event(
            slug="global-climate-strike-new-york-2019",
            title_zh="纽约全球气候罢工",
            title_original="Global Climate Strike — New York",
            summary="青年行动者在纽约组织并参与全球气候行动日节点，AP与ABC报道提供事后及组织者材料。",
            event_date=date(2019, 9, 20),
            country_code="US", country_name="美国", region="New York", city="New York",
            venue="New York City", latitude=40.7128, longitude=-74.0060,
            event_type="strike", issues=["气候变化", "气候正义"], demands=["采取更积极的气候行动"],
            youth_grade="Y1", youth_leadership="confirmed", youth_participant_share="present_unknown", youth_age_definition="ABC报道主要组织者之一19岁；参与者年龄分布未统一报告", youth_evidence="ABC报道纽约游行主要组织者之一为19岁，AP记录青年行动者参与。",
            peaceful=None, review_status="reviewed", confidence=0.9, movement=climate, source=sources["abc-ny"],
        ),
        Event(
            slug="global-climate-strike-berlin-2019",
            title_zh="柏林全球气候罢工",
            title_original="Global Climate Strike — Berlin",
            summary="AP事后报道确认柏林举行全球气候罢工行动，地方组织角色与参与者年龄结构待补。",
            event_date=date(2019, 9, 20),
            country_code="DE", country_name="德国", region="Berlin", city="Berlin",
            venue="Berlin", latitude=52.5200, longitude=13.4050,
            event_type="strike", issues=["气候变化", "气候正义"], demands=["采取更积极的气候行动"],
            youth_grade="Y0", youth_leadership="unknown", youth_participant_share="unknown", youth_age_definition="柏林地方段落未报告参与者年龄", youth_evidence="AP确认柏林地方行动发生，但当地段落只有人数与地点，青年参与状态保持未确认。",
            participant_min=100000, participant_note="AP引述德国警方报告称超过10万人聚集；按下限10万保存，不计入青年参与人数。",
            peaceful=None, review_status="reviewed", confidence=0.84, movement=climate, source=sources["ap-global"],
        ),
        Event(
            slug="global-climate-strike-london-2019",
            title_zh="伦敦全球气候罢工",
            title_original="Global Climate Strike — London",
            summary="英国青年气候罢工的伦敦节点，同日议会出现支持气候罢工的动议。",
            event_date=date(2019, 9, 20),
            country_code="GB", country_name="英国", region="England", city="London",
            venue="London", latitude=51.5072, longitude=-0.1276,
            event_type="strike", issues=["气候变化", "气候正义"], demands=["采取更积极的气候行动"],
            youth_grade="Y3", youth_leadership="unknown", youth_participant_share="present_unknown", youth_age_definition="来源使用学生和青年表述，未报告15—29岁参与者比例", youth_evidence="AP事后报道确认伦敦行动发生，议会文本支持青年参与；地方领导权待核。",
            peaceful=None, review_status="reviewed", confidence=0.85, movement=climate, source=sources["ap-global"],
        ),
        Event(
            slug="columbia-gaza-solidarity-encampment-2024",
            title_zh="哥伦比亚大学加沙声援营地",
            title_original="Columbia Gaza Solidarity Encampment",
            summary="学生在哥伦比亚大学校园建立声援营地并提出撤资等诉求。",
            event_date=date(2024, 4, 17), end_date=date(2024, 4, 30),
            country_code="US", country_name="美国", region="New York", city="New York",
            venue="Columbia University", latitude=40.8075, longitude=-73.9626, geo_precision="campus",
            event_type="encampment", issues=["巴以冲突", "高校治理"], demands=["高校撤资", "停火"],
            youth_grade="Y1", youth_leadership="confirmed", youth_participant_share="present_unknown", youth_age_definition="校园学生口径；未报告15—29岁精确比例", youth_evidence="校园媒体逐日报道学生组织者和学生参与行动。",
            peaceful=None, arrests=None, injuries=None, participant_note="来源报道两轮逮捕，但本版尚未按事件时段统一拆分，逮捕字段保持空缺。", review_status="reviewed", confidence=0.94,
            movement=campus, source=sources["columbia"],
        ),
    ]
    session.add_all(events)
    await session.flush()

    session.add_all([
        EventOrganization(event=events[0], organization=organizations[0], role="organizer", source=sources["mfol"]),
        EventOrganization(event=events[4], organization=organizations[3], role="collective_organizer", source=sources["columbia"]),
    ])
    session.add_all([
        EventIssue(event=event, issue=issue)
        for event in events
        for issue in event.issues
    ])

    session.add_all([
        EventSource(event=events[0], source=sources["mfol"], supports=["event_date", "location", "youth_leadership", "organization_role"]),
        EventSource(event=events[1], source=sources["abc-ny"], supports=["event_date", "location", "youth_leadership", "demands"], quote="The lead organizer for the New York City march, 19-year-old Shiv Soin", page_locator="New York 段落"),
        EventSource(event=events[1], source=sources["ap-ny"], supports=["event_date", "global_action_context"]),
        EventSource(event=events[2], source=sources["ap-global"], supports=["event_date", "location", "participant_min"], quote="German police said more than 100,000 people gathered in front of Berlin’s landmark Brandenburg Gate", page_locator="Berlin 段落"),
        EventSource(event=events[3], source=sources["ap-global"], supports=["event_date", "location", "youth_participation"], quote="Thousands of schoolchildren and their adult supporters demonstrated in London outside the British Parliament.", page_locator="London 段落"),
        EventSource(event=events[4], source=sources["columbia"], supports=["event_date", "end_date", "location", "youth_leadership", "organization_role"]),
    ])

    session.add(PolicyResponse(
        slug="uk-edm-climate-strikes-2019",
        title="英国个别议员提出支持气候罢工的 Early Day Motion，后撤回",
        jurisdiction="英国议会下议院",
        status="withdrawn",
        response_date=date(2019, 9, 20),
        document_type="early_day_motion",
        proposer="提出议员信息待从议会元数据补入",
        withdrawn_date=None,
        summary="该文书属于个别议员提出的议会议程回应，并非下议院通过的决议。议会页面注明随后撤回，撤回日期待补，不计为政策采用。",
        movement=climate,
        event=None,
        source=sources["uk-parliament"],
    ))

    session.add(SurveyIndicator(
        slug="us-youth-turnout-2024",
        name="美国青年投票率估计",
        survey="CIRCLE Youth Electoral Participation",
        wave="2024 General Election",
        country_code="US",
        age_range="18-29",
        value=47.0,
        unit="percent",
        sample_size=None,
        margin_error=None,
        question_wording=None,
        estimate_method="CIRCLE基于Catalist汇总选民档案形成最终估计，修订此前基于出口民调的初步值。",
        denominator="18—29岁具有投票资格人口",
        geographic_coverage="具有可靠年龄资料的40个州；全国估计按CIRCLE方法汇总",
        weight_note="采用CIRCLE于2025年4月发布的最终估计；不是单一问卷原始比例，样本量和误差范围未在该页统一给出。",
        source=sources["circle"],
    ))

    session.add_all([
        Transmission(
            slug="climate-new-york-berlin-2019",
            source_event=events[1], target_event=events[2], source_label="纽约全球气候罢工", target_label="柏林全球气候罢工",
            channel="transnational_network", transmission_type="coordinated_action",
            content_summary="两地参加同一全球气候行动日，属于共同行动关系，不表示存在方向性策略扩散。",
            source_date=date(2019, 9, 20), target_date=date(2019, 9, 20), lag_days=0,
            relation_category="coordination", evidence_grade=None, evidence_summary="两地事后新闻材料分别确认其参与全球气候罢工；尚缺少两地组织直接协调材料。",
            alternative_explanations="共同行动日、全球媒体议程和各地既有组织传统均可导致相似动员，不能据此判定因果方向。",
            confidence=0.7, review_status="candidate", source=sources["ap-global"],
        ),
        Transmission(
            slug="climate-london-berlin-2019",
            source_event=events[3], target_event=events[2], source_label="伦敦全球气候罢工", target_label="柏林全球气候罢工",
            channel="transnational_network", transmission_type="coordinated_action",
            content_summary="伦敦与柏林节点在全球气候行动日形成无方向的共同行动关系。",
            source_date=date(2019, 9, 20), target_date=date(2019, 9, 20), lag_days=0,
            relation_category="coordination", evidence_grade=None, evidence_summary="AP事后报道同时覆盖伦敦和柏林行动，能够确认共同行动，未提供跨城协调证据。",
            alternative_explanations="全球号召和各自国内政治环境均可能解释同日动员，时间差固定为0，不计算传播速度。",
            confidence=0.72, review_status="candidate", source=sources["ap-global"],
        ),
        Transmission(
            slug="mfol-sibling-marches-2018",
            source_event=events[0], source_label="为生命游行华盛顿集会", target_label="组织方记录的全球800余场姊妹游行",
            channel="organizational_network", transmission_type="coordinated_action",
            content_summary="组织方将华盛顿集会与全球姊妹游行记录为同一动员网络的组成部分。",
            source_date=date(2018, 3, 24), target_date=date(2018, 3, 24), lag_days=0,
            relation_category="coordination", evidence_grade=None, evidence_summary="组织方明确记录全球800余场姊妹游行，可支持组织联动；不能单独支持行动策略由华盛顿向外扩散。",
            alternative_explanations="组织方自述仍需与各地独立材料交叉核验，本关系不推算人数或策略来源。",
            confidence=0.68, review_status="candidate", source=sources["mfol"],
        ),
    ])
    await session.commit()


async def main() -> None:
    await init_db()
    async with SessionLocal() as session:
        await seed_countries(session)
        await seed_database(session)


if __name__ == "__main__":
    asyncio.run(main())
