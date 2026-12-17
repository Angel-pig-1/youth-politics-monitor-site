from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Country


COUNTRY_DATA = [
    ("AL", "ALB", "阿尔巴尼亚", "Albania", "Tirana", "巴尔干", 41.3275, 19.8187, False, False, False, None),
    ("AD", "AND", "安道尔", "Andorra", "Andorra la Vella", "南欧", 42.5063, 1.5218, False, False, False, "微型国家"),
    ("AM", "ARM", "亚美尼亚", "Armenia", "Yerevan", "高加索", 40.1792, 44.4991, False, False, False, "高加索国家，纳入欧洲政治研究范围"),
    ("AT", "AUT", "奥地利", "Austria", "Vienna", "中欧", 48.2082, 16.3738, True, False, False, None),
    ("AZ", "AZE", "阿塞拜疆", "Azerbaijan", "Baku", "高加索", 40.4093, 49.8671, False, False, True, "跨洲国家，纳入欧洲政治研究范围"),
    ("BY", "BLR", "白俄罗斯", "Belarus", "Minsk", "东欧", 53.9006, 27.5590, False, False, False, None),
    ("BE", "BEL", "比利时", "Belgium", "Brussels", "西欧", 50.8503, 4.3517, True, False, False, None),
    ("BA", "BIH", "波斯尼亚和黑塞哥维那", "Bosnia and Herzegovina", "Sarajevo", "巴尔干", 43.8563, 18.4131, False, False, False, None),
    ("BG", "BGR", "保加利亚", "Bulgaria", "Sofia", "东南欧", 42.6977, 23.3219, True, False, False, None),
    ("HR", "HRV", "克罗地亚", "Croatia", "Zagreb", "巴尔干", 45.8150, 15.9819, True, False, False, None),
    ("CY", "CYP", "塞浦路斯", "Cyprus", "Nicosia", "南欧", 35.1856, 33.3823, True, False, False, "欧盟成员国，纳入欧洲政治研究范围"),
    ("CZ", "CZE", "捷克", "Czechia", "Prague", "中欧", 50.0755, 14.4378, True, False, False, None),
    ("DK", "DNK", "丹麦", "Denmark", "Copenhagen", "北欧", 55.6761, 12.5683, True, False, False, None),
    ("EE", "EST", "爱沙尼亚", "Estonia", "Tallinn", "波罗的海", 59.4370, 24.7536, True, False, False, None),
    ("FI", "FIN", "芬兰", "Finland", "Helsinki", "北欧", 60.1699, 24.9384, True, False, False, None),
    ("FR", "FRA", "法国", "France", "Paris", "西欧", 48.8566, 2.3522, True, False, False, None),
    ("DE", "DEU", "德国", "Germany", "Berlin", "中欧", 52.5200, 13.4050, True, False, False, None),
    ("GE", "GEO", "格鲁吉亚", "Georgia", "Tbilisi", "高加索", 41.7151, 44.8271, False, False, False, "高加索国家，纳入欧洲政治研究范围"),
    ("GR", "GRC", "希腊", "Greece", "Athens", "南欧", 37.9838, 23.7275, True, False, False, None),
    ("HU", "HUN", "匈牙利", "Hungary", "Budapest", "中欧", 47.4979, 19.0402, True, False, False, None),
    ("IS", "ISL", "冰岛", "Iceland", "Reykjavik", "北欧", 64.1466, -21.9426, False, True, False, None),
    ("IE", "IRL", "爱尔兰", "Ireland", "Dublin", "西欧", 53.3498, -6.2603, True, False, False, None),
    ("IT", "ITA", "意大利", "Italy", "Rome", "南欧", 41.9028, 12.4964, True, False, False, None),
    ("KZ", "KAZ", "哈萨克斯坦", "Kazakhstan", "Astana", "跨洲", 51.1694, 71.4491, False, False, True, "跨洲国家，欧洲部分及欧洲政治联系纳入观察"),
    ("XK", "XKX", "科索沃", "Kosovo", "Pristina", "巴尔干", 42.6629, 21.1655, False, False, False, "地位存在争议；为保持逐国覆盖，使用用户自定义代码XK单列"),
    ("LV", "LVA", "拉脱维亚", "Latvia", "Riga", "波罗的海", 56.9496, 24.1052, True, False, False, None),
    ("LI", "LIE", "列支敦士登", "Liechtenstein", "Vaduz", "中欧", 47.1410, 9.5209, False, True, False, "微型国家"),
    ("LT", "LTU", "立陶宛", "Lithuania", "Vilnius", "波罗的海", 54.6872, 25.2797, True, False, False, None),
    ("LU", "LUX", "卢森堡", "Luxembourg", "Luxembourg", "西欧", 49.6116, 6.1319, True, False, False, None),
    ("MT", "MLT", "马耳他", "Malta", "Valletta", "南欧", 35.8989, 14.5146, True, False, False, "微型国家"),
    ("MD", "MDA", "摩尔多瓦", "Moldova", "Chisinau", "东欧", 47.0105, 28.8638, False, False, False, None),
    ("MC", "MCO", "摩纳哥", "Monaco", "Monaco", "西欧", 43.7384, 7.4246, False, False, False, "微型国家"),
    ("ME", "MNE", "黑山", "Montenegro", "Podgorica", "巴尔干", 42.4304, 19.2594, False, False, False, None),
    ("NL", "NLD", "荷兰", "Netherlands", "Amsterdam", "西欧", 52.3676, 4.9041, True, False, False, None),
    ("MK", "MKD", "北马其顿", "North Macedonia", "Skopje", "巴尔干", 41.9981, 21.4254, False, False, False, None),
    ("NO", "NOR", "挪威", "Norway", "Oslo", "北欧", 59.9139, 10.7522, False, True, False, None),
    ("PL", "POL", "波兰", "Poland", "Warsaw", "中欧", 52.2297, 21.0122, True, False, False, None),
    ("PT", "PRT", "葡萄牙", "Portugal", "Lisbon", "南欧", 38.7223, -9.1393, True, False, False, None),
    ("RO", "ROU", "罗马尼亚", "Romania", "Bucharest", "东南欧", 44.4268, 26.1025, True, False, False, None),
    ("RU", "RUS", "俄罗斯", "Russia", "Moscow", "跨洲", 55.7558, 37.6173, False, False, True, "跨洲国家，欧洲部分及欧洲政治联系纳入观察"),
    ("SM", "SMR", "圣马力诺", "San Marino", "San Marino", "南欧", 43.9424, 12.4578, False, False, False, "微型国家"),
    ("RS", "SRB", "塞尔维亚", "Serbia", "Belgrade", "巴尔干", 44.7866, 20.4489, False, False, False, None),
    ("SK", "SVK", "斯洛伐克", "Slovakia", "Bratislava", "中欧", 48.1486, 17.1077, True, False, False, None),
    ("SI", "SVN", "斯洛文尼亚", "Slovenia", "Ljubljana", "中欧", 46.0569, 14.5058, True, False, False, None),
    ("ES", "ESP", "西班牙", "Spain", "Madrid", "南欧", 40.4168, -3.7038, True, False, False, None),
    ("SE", "SWE", "瑞典", "Sweden", "Stockholm", "北欧", 59.3293, 18.0686, True, False, False, None),
    ("CH", "CHE", "瑞士", "Switzerland", "Bern", "中欧", 46.9480, 7.4474, False, True, False, None),
    ("TR", "TUR", "土耳其", "Türkiye", "Ankara", "跨洲", 39.9334, 32.8597, False, False, True, "跨洲国家，欧洲部分及欧洲政治联系纳入观察"),
    ("UA", "UKR", "乌克兰", "Ukraine", "Kyiv", "东欧", 50.4501, 30.5234, False, False, False, None),
    ("GB", "GBR", "英国", "United Kingdom", "London", "西欧", 51.5072, -0.1276, False, False, False, None),
    ("VA", "VAT", "梵蒂冈", "Vatican City", "Vatican City", "南欧", 41.9029, 12.4534, False, False, False, "微型国家"),
    ("US", "USA", "美国", "United States", "Washington, D.C.", "北美", 38.9072, -77.0369, False, False, False, "美欧比较研究中的美国对照档案"),
]

EUROPEAN_COUNTRY_CODES = tuple(item[0] for item in COUNTRY_DATA if item[0] != "US")


async def seed_countries(session: AsyncSession) -> None:
    existing = set((await session.scalars(select(Country.code))).all())
    for code, iso3, name_zh, name_en, capital, subregion, latitude, longitude, in_eu, in_efta, is_transcontinental, status_note in COUNTRY_DATA:
        if code not in existing:
            session.add(Country(
                code=code, iso3=iso3, name_zh=name_zh, name_en=name_en, capital=capital,
                subregion=subregion, latitude=latitude, longitude=longitude, in_eu=in_eu,
                in_efta=in_efta, is_transcontinental=is_transcontinental, status_note=status_note,
            ))
    await session.commit()
