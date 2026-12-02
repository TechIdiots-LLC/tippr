# The contents of this file are subject to the Common Public Attribution
# License Version 1.0. (the "License"); you may not use this file except in
# compliance with the License. You may obtain a copy of the License at
# http://code.reddit.com/LICENSE. The License is based on the Mozilla Public
# License Version 1.1, but Sections 14 and 15 have been added to cover use of
# software over a computer network and provide for limited attribution for the
# Original Developer. In addition, Exhibit A has been modified to be consistent
# with Exhibit B.
#
# Software distributed under the License is distributed on an "AS IS" basis,
# WITHOUT WARRANTY OF ANY KIND, either express or implied. See the License for
# the specific language governing rights and limitations under the License.
#
# The Original Code is reddit.
#
# The Original Developer is the Initial Developer.  The Initial Developer of
# the Original Code is reddit Inc.
#
# All portions of the code written by reddit are Copyright (c) 2006-2015 reddit
# Inc. All Rights Reserved.
# 
# Portions created by TechIdiots LLC (Tippr) are Copyright (c) 2026
# TechIdiots LLC. All Rights Reserved.
###############################################################################

from datetime import datetime, timedelta

from pylons import app_globals as g
from pylons import tmpl_context as c
from pylons.i18n import _
from sqlalchemy.exc import IntegrityError

from r2.controllers.tippr_base import TipprController
from r2.lib.emailer import _system_email
from r2.lib.errors import MessageError
from r2.lib.filters import _force_unicode
from r2.lib.hooks import get_hook
from r2.lib.pages import GoldGiftCodeEmail
from r2.lib.strings import strings
from r2.lib.validator import (
    VInt,
    VModhash,
    VPrintable,
    VUser,
    validatedForm,
)
from r2.models import (
    Account,
    Comment,
    Email,
    NotFound,
    Thing,
    admintools,
    append_random_bottlecap_phrase,
    create_claimed_gold,
    create_gift_gold,
    create_gold_code,
    coins_lock,
    generate_token,
    make_gold_message,
    retrieve_gold_transaction,
    send_system_message,
    update_gold_transaction,
)

BLOB_TTL = 86400 * 30

def _gold_support():
    """Where gold messages send people: the contact page's gold section."""
    from r2.lib import site_info
    return site_info.gold_support()



def generate_blob(data):
    passthrough = generate_token(15)

    g.hardcache.set("payment_blob-" + passthrough,
                    data, BLOB_TTL)
    g.log.info("just set payment_blob-%s", passthrough)
    return passthrough


def get_blob(code):
    key = "payment_blob-" + code
    with g.make_lock("payment_blob", "payment_blob_lock-" + code):
        blob = g.hardcache.get(key)
        if not blob:
            raise NotFound("No payment_blob-" + code)
        if blob.get('status', None) != 'initialized':
            raise ValueError("payment_blob %s has status = %s" %
                             (code, blob.get('status', None)))
        blob['status'] = "locked"
        g.hardcache.set(key, blob, BLOB_TTL)
    return key, blob


def update_blob(code, updates=None):
    blob = g.hardcache.get("payment_blob-%s" % code)
    if not blob:
        raise NotFound("No payment_blob-" + code)
    if blob.get('account_id', None) != c.user._id:
        raise ValueError("%s doesn't have access to payment_blob %s" %
                         (c.user._id, code))

    for item, value in updates.items():
        blob[item] = value
    g.hardcache.set("payment_blob-%s" % code, blob, BLOB_TTL)


def months_and_days_from_pennies(pennies):
    year_pennies = g.gold_year_price.pennies
    month_pennies = g.gold_month_price.pennies

    if pennies >= year_pennies:
        years = pennies // year_pennies
        months = 12 * years
        days  = 366 * years
    else:
        months = pennies // month_pennies
        days   = 31 * months
    return (months, days)

def send_gift(buyer, recipient, months, days, signed, giftmessage,
              thing_fullname, note=None):
    admintools.adjust_gold_expiration(recipient, days=days)

    # increment num_gildings for all types of gildings not to themselves
    if buyer != recipient:
        buyer._incr("num_gildings")

    if thing_fullname:
        thing = Thing._by_fullname(thing_fullname, data=True)
        thing._gild(buyer)
        if isinstance(thing, Comment):
            gilding_type = 'comment gild'
        else:
            gilding_type = 'post gild'
    else:
        thing = None
        get_hook('user.gild').call(recipient=recipient, gilder=buyer)
        gilding_type = 'user gild'

    if signed:
        sender = buyer.name
        md_sender = "/u/%s" % sender
        repliable = True
    else:
        sender = "an anonymous tippr user"
        md_sender = "an anonymous tippr user"

        if buyer.name in g.live_config["proxy_gilding_accounts"]:
            repliable = False
        else:    
            repliable = True

    create_gift_gold(buyer._id, recipient._id, days, c.start_time, signed, note, gilding_type)

    if months == 1:
        amount = "a month"
    else:
        amount = "%d months" % months

    if not thing:
        subject = 'Let there be gold! %s just sent you tippr gold!' % sender
        message = strings.youve_got_gold % dict(sender=md_sender, amount=amount)
    else:
        url = thing.make_permalink_slow()
        if isinstance(thing, Comment):
            subject = 'Your comment has been gilded!'
            message = strings.youve_been_gilded_comment 
            message %= {'sender': md_sender, 'url': url}
        else:
            subject = 'Your submission has been gilded!'
            message = strings.youve_been_gilded_link 
            message %= {'sender': md_sender, 'url': url}

    if giftmessage and giftmessage.strip():
        message += ("\n\n" + strings.giftgold_note + 
                    _force_unicode(giftmessage) + '\n\n----')

    message += '\n\n' + strings.gold_benefits_msg
    if g.lounge_vault:
        message += '\n\n' + strings.lounge_msg
    message = append_random_bottlecap_phrase(message)

    if not signed:
        if not repliable:
            message += '\n\n' + strings.unsupported_respond_to_gilder
        else:
            message += '\n\n' + strings.respond_to_anonymous_gilder

    try:
        send_system_message(recipient, subject, message, author=buyer,
                            distinguished='gold-auto', repliable=repliable,
                            signed=signed)
    except MessageError:
        g.log.error('send_gift: could not send system message')

    g.log.info("{} gifted {} to {}".format(buyer.name, amount, recipient.name))
    return thing


def send_gold_code(buyer, months, days,
                   trans_id=None, payer_email='', pennies=0, buyer_email=None):
    if buyer:
        paying_id = buyer._id
        buyer_name = buyer.name
    else:
        paying_id = buyer_email
        buyer_name = buyer_email
    code = create_gold_code(trans_id, payer_email,
                            paying_id, pennies, days, c.start_time)
    # format the code so it's easier to read (XXXXX-XXXXX)
    split_at = len(code) // 2
    code = code[:split_at] + '-' + code[split_at:]

    if months == 1:
        amount = "a month"
    else:
        amount = "%d months" % months

    subject = _('Your gold gift code has been generated!')
    message = _('Here is your gift code for %(amount)s of tippr gold:\n\n'
                '%(code)s\n\nThe recipient (or you!) can enter it at '
                '%(site)s/gold or go directly to '
                '%(site)s/thanks/%(code)s to claim it.'
              ) % {'amount': amount, 'code': code,
                   'site': g.https_endpoint.rstrip('/')}

    if buyer:
        # bought by a logged-in user, send a tippr PM
        message = append_random_bottlecap_phrase(message)
        send_system_message(buyer, subject, message, distinguished='gold-auto')
    else:
        # bought by a logged-out user, send an email
        contents = GoldGiftCodeEmail(message=message).render(style='email')
        _system_email(buyer_email, contents, Email.Kind.GOLD_GIFT_CODE)
                      
    g.log.info("%s bought a gold code for %s", buyer_name, amount)
    return code


class IpnController(TipprController):
    # Used when buying gold with coins
    @validatedForm(VUser(),
                   VModhash(),
                   months = VInt("months"),
                   passthrough = VPrintable("passthrough", max_length=50))
    def POST_spendcoins(self, form, jquery, months, passthrough):
        if months is None or months < 1:
            form.set_text(".status", _("nice try."))
            return

        days = months * 31

        if not passthrough:
            raise ValueError("/spendcoins got no passthrough?")

        blob_key, payment_blob = get_blob(passthrough)
        if payment_blob["goldtype"] not in ("gift", "code", "onetime"):
            raise ValueError("/spendcoins payment_blob %s has goldtype %s" %
                             (passthrough, payment_blob["goldtype"]))

        if payment_blob["account_id"] != c.user._id:
            fmt = ("/spendcoins payment_blob %s has userid %d " +
                   "but c.user._id is %d")
            raise ValueError(fmt % passthrough,
                             payment_blob["account_id"],
                             c.user._id)

        if payment_blob["goldtype"] == "gift":
            signed = payment_blob["signed"]
            giftmessage = _force_unicode(payment_blob["giftmessage"])
            recipient_name = payment_blob["recipient"]

            try:
                recipient = Account._by_name(recipient_name)
            except NotFound:
                raise ValueError("Invalid username %s in spendcoins, buyer = %s"
                                 % (recipient_name, c.user.name))

            if recipient._deleted:
                form.set_text(".status", _("that user has deleted their account"))
                return

        redirect_to_spent = False
        thing = None

        with coins_lock(c.user):
            if not c.user.employee and c.user.gold_coins < months:
                msg = "%s is trying to sneak around the coin check"
                msg %= c.user.name
                raise ValueError(msg)

            if payment_blob["goldtype"] == "gift":
                thing_fullname = payment_blob.get("thing")
                thing = send_gift(c.user, recipient, months, days, signed,
                                  giftmessage, thing_fullname)
                form.set_text(".status", _("the gold has been delivered!"))
            elif payment_blob["goldtype"] == "code":
                try:
                    send_gold_code(c.user, months, days)
                except MessageError:
                    msg = _("there was an error creating a gift code. "
                            "please try again later, or contact %(email)s "
                            "for assistance.") % {'email': _gold_support()}
                    form.set_text(".status", msg)
                    return
                form.set_text(".status",
                              _("the gift code has been messaged to you!"))
            elif payment_blob["goldtype"] == "onetime":
                admintools.adjust_gold_expiration(c.user, days=days)
                form.set_text(".status", _("the gold has been delivered!"))

            redirect_to_spent = True

            if not c.user.employee:
                c.user.gold_coins -= months
                c.user._commit()

        form.find("button").hide()

        payment_blob["status"] = "processed"
        g.hardcache.set(blob_key, payment_blob, BLOB_TTL)

        if thing:
            gilding_message = make_gold_message(thing, user_gilded=True)
            jquery.gild_thing(thing_fullname, gilding_message, thing.gildings)
        elif redirect_to_spent:
            form.redirect("/gold/thanks?v=spent-coins")



class Webhook:
    def __init__(self, passthrough=None, transaction_id=None, subscr_id=None,
                 pennies=None, months=None, payer_email='', payer_id='',
                 goldtype=None, buyer=None, recipient=None, signed=False,
                 giftmessage=None, thing=None, buyer_email=None):
        self.passthrough = passthrough
        self.transaction_id = transaction_id
        self.subscr_id = subscr_id
        self.pennies = pennies
        self.months = months
        self.payer_email = payer_email
        self.payer_id = payer_id
        self.goldtype = goldtype
        self.buyer = buyer
        self.buyer_email = buyer_email
        self.recipient = recipient
        self.signed = signed
        self.giftmessage = giftmessage
        self.thing = thing

    def load_blob(self):
        payment_blob = validate_blob(self.passthrough)
        self.goldtype = payment_blob['goldtype']
        self.buyer = payment_blob.get('buyer')
        self.buyer_email = payment_blob.get('email')
        self.recipient = payment_blob.get('recipient')
        self.signed = payment_blob.get('signed', False)
        self.giftmessage = payment_blob.get('giftmessage')
        thing = payment_blob.get('thing')
        self.thing = thing._fullname if thing else None

    def __repr__(self):
        return '<{}: transaction {}>'.format(self.__class__.__name__, self.transaction_id)


def complete_gold_purchase(webhook):
    """After receiving a message from a payment processor, apply gold.

    Shared endpoint for all payment processing systems. Validation of gold
    purchase (sender, recipient, etc.) should happen before hitting this.

    """

    secret = webhook.passthrough
    transaction_id = webhook.transaction_id
    payer_email = webhook.payer_email
    payer_id = webhook.payer_id
    subscr_id = webhook.subscr_id
    pennies = webhook.pennies
    months = webhook.months
    goldtype = webhook.goldtype
    buyer = webhook.buyer
    buyer_email = webhook.buyer_email
    recipient = webhook.recipient
    signed = webhook.signed
    giftmessage = webhook.giftmessage
    thing = webhook.thing

    days = days_from_months(months)

    # locking isn't necessary for code purchases
    if goldtype == 'code':
        send_gold_code(buyer, months, days, transaction_id,
                       payer_email, pennies, buyer_email)
        # the rest of the function isn't needed for a code purchase
        return

    gold_recipient = recipient or buyer
    with gold_recipient.get_read_modify_write_lock() as lock:
        gold_recipient.update_from_cache(lock)

        secret_pieces = [goldtype]
        if goldtype == 'gift':
            secret_pieces.append(recipient.name)
        secret_pieces.append(secret or transaction_id)
        secret = '-'.join(secret_pieces)

        if goldtype == 'onetime':
            admintools.adjust_gold_expiration(buyer, days=days)
            subject = "thanks for buying tippr gold!"
            if g.lounge_vault:
                message = strings.lounge_msg
            else:
                message = ":)"

        elif goldtype == 'coins':
            buyer._incr('gold_coins', months)
            subject = "thanks for buying gold!"
            message = ("To spend them, visit %s://%s/gold or your "
                       "favorite person's userpage." % (g.default_scheme,
                                                        g.domain))

        elif goldtype == 'gift':
            send_gift(buyer, recipient, months, days, signed, giftmessage,
                      thing)
            subject = "thanks for giving tippr gold!"
            message = "Your gift to %s has been delivered." % recipient.name

        try:
            create_claimed_gold(transaction_id, payer_email, payer_id,
                                pennies, days, secret, buyer._id,
                                c.start_time, subscr_id=subscr_id,
                                status='processed')
        except IntegrityError:
            g.log.error('gold: got duplicate gold transaction')

        try:
            message = append_random_bottlecap_phrase(message)
            send_system_message(buyer, subject, message,
                                distinguished='gold-auto')
        except MessageError:
            g.log.error('complete_gold_purchase: send_system_message error')


class GoldException(Exception): pass


def validate_blob(custom):
    """Validate payment_blob and return a dict with everything looked up."""
    ret = {}

    if not custom:
        raise GoldException('no custom')

    payment_blob = g.hardcache.get('payment_blob-%s' % str(custom))
    if not payment_blob:
        raise GoldException('no payment_blob')

    if 'account_id' in payment_blob and 'account_name' in payment_blob:
        try:
            buyer = Account._byID(payment_blob['account_id'], data=True)
            ret['buyer'] = buyer
        except NotFound:
            raise GoldException('bad account_id')

        if not buyer.name.lower() == payment_blob['account_name'].lower():
            raise GoldException('buyer mismatch')
    elif 'email' in payment_blob:
        ret['email'] = payment_blob['email']
    else:
        raise GoldException('no account_id or email')

    goldtype = payment_blob['goldtype']
    ret['goldtype'] = goldtype

    if goldtype == 'gift':
        recipient_name = payment_blob.get('recipient', None)
        if not recipient_name:
            raise GoldException('gift missing recpient')
        try:
            recipient = Account._by_name(recipient_name)
            ret['recipient'] = recipient
        except NotFound:
            raise GoldException('bad recipient')
        thing_fullname = payment_blob.get('thing', None)
        if thing_fullname:
            try:
                ret['thing'] = Thing._by_fullname(thing_fullname)
            except NotFound:
                raise GoldException('bad thing')
        ret['signed'] = payment_blob.get('signed', False)
        giftmessage = payment_blob.get('giftmessage')
        giftmessage = _force_unicode(giftmessage) if giftmessage else None
        ret['giftmessage'] = giftmessage
    elif goldtype not in ('onetime', 'coins', 'code'):
        raise GoldException('bad goldtype')

    return ret


def days_from_months(months):
    if months >= 12:
        assert months % 12 == 0
        years = months // 12
        days = years * 366
    else:
        days = months * 31
    return days


def subtract_gold_days(user, days):
    user.gold_expiration -= timedelta(days=days)
    if (user.gold_expiration < datetime.now(g.display_tz) and
            not getattr(user, "gold_permanent", False)):
        admintools.degolden(user)
    user._commit()


def subtract_gold_coins(user, num):
    user._incr('gold_coins', -num)


def reverse_gold_purchase(transaction_id):
    transaction = retrieve_gold_transaction(transaction_id)

    if not transaction:
        raise GoldException('gold_table %s not found' % transaction_id)

    buyer = Account._byID(int(transaction.account_id), data=True)
    recipient = None
    days = transaction.days
    months = days // 31

    if transaction.subscr_id:
        goldtype = 'autorenew'
    else:
        secret = transaction.secret
        pieces = secret.split('-')
        goldtype = pieces[0]

    if goldtype == 'gift':
        recipient_name, secret = pieces[1:]
        recipient = Account._by_name(recipient_name)

    gold_recipient = recipient or buyer
    with gold_recipient.get_read_modify_write_lock() as lock:
        gold_recipient.update_from_cache(lock)

        if goldtype in ('onetime', 'autorenew'):
            subtract_gold_days(buyer, days)

        elif goldtype == 'coins':
            subtract_gold_coins(buyer, months)

        elif goldtype == 'gift':
            subtract_gold_days(recipient, days)
            subject = 'your gifted gold has been reversed'
            message = 'sorry, but the payment was reversed'
            send_system_message(recipient, subject, message)
    update_gold_transaction(transaction_id, 'reversed')
