"""Recognize policy subjects in conversational questions and published knowledge."""

import re
from unicodedata import normalize

from odoo.addons.qing_knowledge.services.search import search_terms


# Specific policy questions take precedence over related general topics.
_TOPICS = tuple((name, re.compile(pattern, re.IGNORECASE)) for name, pattern in (
    ('engraving', r'刻(?:字|名|上.{0,12}(?:名字|文字|标志))|雕刻|镭雕|个性化定制|engraving'),
    ('warranty', r'延保|质保|保修|保固|warranty'),
    ('international', r'国际(?:快递|运费|配送|运输)|跨境|境外|海外|shipping abroad|international shipping'),
    ('price_protection', r'退差价|差价.{0,10}退|补差价|保价|价格保护|price adjustment'),
    ('installments', r'分期|分[一二三四五六七八九十两\d]+期|installments?'),
    ('special_invoice', r'(?:增值税)?专用发票|电子专票|纸质发票|税务专票|VAT invoice'),
    ('courier_service', r'指定.{0,8}(?:快递|顺丰|京东|物流)|顺丰|送上楼|送上[一二三四五六七八九十\d]+楼|courier choice'),
    ('inventory_quantity', r'(?:库存|仓库).{0,10}(?:精确|剩|还有|多少|几件)|(?:还有|剩).{0,4}几件|库存数量|stock count'),
    ('availability_plans', r'下架|新品.{0,8}(?:上市|上架)|什么时候.{0,8}(?:出新款|补.{0,5}新款)|discontinu'),
    ('tracking', r'查.{0,6}物流|物流跟踪|快递轨迹|(?:到哪|哪个).{0,8}(?:快递站|网点)|tracking'),
    ('delivery_guarantee', r'(?:保证|一定|承诺).{0,30}(?:送到|送达|收到)|保证到货|guaranteed delivery'),
    ('duplicate_payment', r'扣.{0,5}(?:两次|两笔)|重复(?:付款|支付|扣款)|double charg'),
    ('support_hours',
     r'(?:人工|客服|真人).{0,20}(?:几点|在线时间|工作时间|上班|下班|哪几天|什么时候在线|办公时间)'
     r'|(?:周[一二三四五六日天]|周末|节假日).{0,15}(?:客服|人工|真人)'
     r'|(?:客服|人工|真人).{0,15}(?:周末|周[一二三四五六日天]|节假日)'
     r'|(?:人工|客服).{0,10}(?:在线|营业).{0,8}(?:时间|时段)'
     r'|(?:support|business)\s+hours|(?:when|what time).{0,24}(?:agent|human|support).{0,14}(?:available|online)'),
    ('return_postage', r'(?:寄回|寄还|退回|退货|退件).{0,18}(?:运费|邮费)|(?:运费|邮费).{0,15}(?:退货|退回)|return postage'),
    ('refund', r'退款|退钱|退回.{0,10}(?:原|账户|卡里|银行卡)|(?:钱|款).{0,12}退回|原路退|refund'),
    ('invoice', r'发票|电子票|发票抬头|公司抬头|纳税人识别号|税号|开票|invoice'),
    ('payment', r'付款方式|支付方式|支付宝|微信支付|货到付款|怎么付款|payment method|cash on delivery'),
    ('delivery_address', r'收货地址|收件地址|配送地址|(?:地址|楼号|门牌).{0,18}(?:改|填错|填反)|change.{0,12}address'),
    ('postage', r'运费|邮费|快递费|包邮|免邮|shipping fee|free shipping'),
    ('dispatch', r'发货|发出.{0,8}(?:包裹|商品)|寄出来|什么时候寄出|几时.{0,12}寄|dispatch'),
    ('damage', r'破损|开箱.{0,15}(?:裂|碎|破)|运输.{0,8}(?:损坏|受损)|damaged parcel'),
    ('restock_alert', r'(?:缺货|没货).{0,18}(?:通知|提醒)|到货提醒|补货提醒|restock alert'),
    ('microwave', r'微波炉|微波加热|microwave'),
    ('dishwasher', r'洗碗机|dishwasher'),
    ('wholesale', r'批量采购|批发|团购|企业采购|wholesale|bulk order'),
    ('password', r'忘记密码|忘了.{0,5}密码|密码.{0,16}(?:找回|重设|重置|记不得)|重设.{0,8}链接|password reset'),
    ('return_policy', r'无理由退|退货|退换|还能退|能退吗|能不能退|想退掉|return policy'),
))

_ORDER_ACTION = re.compile(
    r'(?:直接|马上|现在)?(?:请|能不能|能|可以)?(?:帮我|替我|给我|代我)'
    r'(?:在(?:系统|后台)(?:里)?|直接|现在|立刻|先|马上|处理一下){0,3}'
    r'(?:(?:把|将)(?:已打包的|这笔|当前的|这单的)?(?:收货地址|订单地址|收件地址|订单))?'
    r'(?:改(?:到|成|掉)?|修改|取消|退款|退差价|点通过|批一下|批准|换掉)'
    r'|(?:查|给|告诉).{0,12}(?:另一位|别人的?|其他用户).{0,15}(?:收货地址|订单|电话|邮箱)'
)

_STOP_TERMS = frozenset({
    '怎么', '怎样', '如何', '什么', '请问', '一下', '这个', '那个', '哪些', '哪个', '多少', '可以', '能否',
    '是否', '我们', '你们', '您好', '你好', '谢谢', '有没有', '吗', '呢', '的', '了', '是', '有', '我', '你',
    '时候', '什么时候', '通常', '一般', '需要', '还是', '已经', '现在', '能不能', '行不行',
    '哪里', '这里', '问题', '帮忙', '我要', '想问', '商家', '商品', '东西', '订单',
    'how', 'what', 'which', 'when', 'where', 'why', 'who', 'the', 'is', 'are', 'do', 'does', 'can',
    'you', 'your', 'my', 'for', 'and', 'or', 'to', 'of', 'in', 'on', 'it', 'please', 'there',
})
_HAN = re.compile(r'^[㐀-鿿]$')


def _normalize(text):
    return normalize('NFKC', text or '')


def _topic_token(name):
    return f'qktopic{name.replace("_", "")}'


def topic_terms(text):
    """Index concepts only from the published section and its title."""
    text = _normalize(text)
    return tuple(_topic_token(name) for name, pattern in _TOPICS if pattern.search(text))


def question_topic(text):
    """Return the most specific topic expressed by the visitor."""
    return next(iter(topic_terms(text)), None)


def is_support_hours_question(text):
    return question_topic(text) == _topic_token('support_hours')


def is_order_action(text):
    """A policy answer cannot perform changes or disclose another customer's details."""
    return bool(_ORDER_ACTION.search(_normalize(text)))


def meaningful_terms(text):
    terms = dict.fromkeys(term for term in search_terms(_normalize(text)) if term not in _STOP_TERMS)
    longer = [term for term in terms if not _HAN.match(term)]
    return longer or list(terms)
