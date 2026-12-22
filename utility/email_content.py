"""Every email Seleno sends: sender names, subjects and bodies, in every language.

To change the wording of an email, edit COPY below. Nothing else in the codebase
should contain email text: code calls one of the functions at the bottom of this
file and hands the result to send_email.

    message = email_content.password_changed(user.language, contact_url=url)
    send_email(app, 'auth', [address], message.subject, message.body)

Spanish lives here rather than in messages.po because an email is written in the
recipient's language, which is often not the language of whoever triggered it.
Keep every {placeholder} when editing a translation.
"""
from collections import namedtuple

from models.store import format_pence

Email = namedtuple('Email', 'subject body')

DEFAULT_LANGUAGE = 'en'

SENDER_NAMES = {
    'auth': 'Seleno',
    'support': 'Seleno Support',
}

SIGN_OFF = {
    'en': 'Clear skies,\nThe Seleno team',
    'es': '¡Cielos despejados!\nEl equipo de Seleno',
}

TEST_ORDER_NOTICE = {
    'en': 'THIS IS A TEST ORDER. No money was taken and nothing will be sent.',
    'es': 'ESTE ES UN PEDIDO DE PRUEBA. No se ha cobrado nada y no se enviará nada.',
}

ORDER_LABELS = {
    'en': {'delivery': 'Delivery', 'total': 'Total'},
    'es': {'delivery': 'Entrega', 'total': 'Total'},
}

COPY = {
    # --- Account ------------------------------------------------------------
    'two_factor_code': {
        'en': {
            'subject': 'Your Seleno sign-in code',
            'body': (
                'Hello {username},\n\n'
                'Use this code to finish signing in to Seleno:\n\n'
                '    {code}\n\n'
                'It expires in {minutes} minutes and can only be used once.\n\n'
                "If this wasn't you, someone may know your password. "
                'Please change it as soon as you can.'
            ),
        },
        'es': {
            'subject': 'Tu código de acceso a Seleno',
            'body': (
                'Hola, {username}:\n\n'
                'Usa este código para terminar de iniciar sesión en Seleno:\n\n'
                '    {code}\n\n'
                'Caduca en {minutes} minutos y solo se puede usar una vez.\n\n'
                'Si no has sido tú, es posible que alguien conozca tu contraseña. '
                'Cámbiala lo antes posible.'
            ),
        },
    },
    'password_reset': {
        'en': {
            'subject': 'Reset your Seleno password',
            'body': (
                'Hello {username},\n\n'
                'We received a request to reset the password for your Seleno account. '
                'You can choose a new one here:\n\n'
                '{url}\n\n'
                'This link expires in {minutes} minutes and stops working once your '
                'password has been changed.\n\n'
                "If you didn't ask for this, you can ignore this email. "
                'Your password will stay the same.'
            ),
        },
        'es': {
            'subject': 'Restablece tu contraseña de Seleno',
            'body': (
                'Hola, {username}:\n\n'
                'Hemos recibido una solicitud para restablecer la contraseña de tu cuenta '
                'de Seleno. Puedes elegir una nueva aquí:\n\n'
                '{url}\n\n'
                'Este enlace caduca en {minutes} minutos y deja de funcionar en cuanto '
                'se cambia la contraseña.\n\n'
                'Si no lo has solicitado, puedes ignorar este correo. '
                'Tu contraseña seguirá siendo la misma.'
            ),
        },
    },
    'password_changed': {
        'en': {
            'subject': 'Your Seleno password was changed',
            'body': (
                'Hello {username},\n\n'
                'The password for your Seleno account has just been changed. '
                'If this was you, there is nothing more to do.\n\n'
                "If it wasn't, please contact us straight away:\n\n"
                '{contact_url}'
            ),
        },
        'es': {
            'subject': 'Se ha cambiado tu contraseña de Seleno',
            'body': (
                'Hola, {username}:\n\n'
                'Se acaba de cambiar la contraseña de tu cuenta de Seleno. '
                'Si has sido tú, no tienes que hacer nada más.\n\n'
                'Si no has sido tú, ponte en contacto con nosotros de inmediato:\n\n'
                '{contact_url}'
            ),
        },
    },

    # --- Support ------------------------------------------------------------
    'ticket_received': {
        'en': {
            'subject': 'We received your message (Ticket #{ticket_id})',
            'body': (
                'Hello,\n\n'
                "Thanks for getting in touch. We've received your message and opened "
                'ticket #{ticket_id}.\n\n'
                "We'll reply to this email address as soon as we can.\n\n"
                '{next_step}\n\n'
                "If you didn't contact Seleno, you can safely ignore this message."
            ),
            'next_step_account': (
                'You can follow the conversation or add more details on your ticket page:\n\n'
                '{ticket_url}'
            ),
            'next_step_guest': 'If you have anything to add, reply to this email and it will reach our support team.',
        },
        'es': {
            'subject': 'Hemos recibido tu mensaje (Ticket n.º {ticket_id})',
            'body': (
                'Hola:\n\n'
                'Gracias por escribirnos. Hemos recibido tu mensaje y abierto el '
                'ticket n.º {ticket_id}.\n\n'
                'Te responderemos a esta dirección lo antes posible.\n\n'
                '{next_step}\n\n'
                'Si no te has puesto en contacto con Seleno, puedes ignorar este mensaje.'
            ),
            'next_step_account': (
                'Puedes seguir la conversación o añadir más detalles en la página de tu ticket:\n\n'
                '{ticket_url}'
            ),
            'next_step_guest': 'Si quieres añadir algo, responde a este correo y llegará a nuestro equipo de soporte.',
        },
    },
    'ticket_reply': {
        'en': {
            'subject': 'Re: Your Seleno support request (Ticket #{ticket_id})',
            'body': '{reply}\n\n{next_step}\n\nTicket #{ticket_id}',
            'next_step_account': (
                'To reply, please use your ticket page so your message stays with the conversation:\n\n'
                '{ticket_url}'
            ),
            'next_step_guest': 'To reply, just answer this email and it will reach our support team.',
        },
        'es': {
            'subject': 'Re: Tu solicitud de soporte de Seleno (Ticket n.º {ticket_id})',
            'body': '{reply}\n\n{next_step}\n\nTicket n.º {ticket_id}',
            'next_step_account': (
                'Para responder, usa la página de tu ticket y así tu mensaje quedará en la conversación:\n\n'
                '{ticket_url}'
            ),
            'next_step_guest': 'Para responder, contesta a este correo y llegará a nuestro equipo de soporte.',
        },
    },
    # Goes to the Seleno team, so English only
    'ticket_alert': {
        'en': {
            'subject': 'New support ticket #{ticket_id}: {title}',
            'body': (
                'A new support ticket has been opened.\n\n'
                'Ticket: #{ticket_id}\n'
                'From: {email}\n'
                'Type: {message_type}\n'
                'Title: {title}\n'
                '{attachment_line}\n'
                'Message:\n{message}\n\n'
                'Read and reply here, so the answer is saved on the ticket:\n'
                '{admin_url}'
            ),
        },
    },

    # Goes to the Seleno team, so English only
    'ticket_customer_reply': {
        'en': {
            'subject': 'New reply on support ticket #{ticket_id}: {title}',
            'body': (
                'A customer has replied on their support ticket.\n\n'
                'Ticket: #{ticket_id}\n'
                'From: {email}\n'
                'Title: {title}\n'
                '{attachment_line}\n'
                'Message:\n{message}\n\n'
                'Read and reply here, so the answer is saved on the ticket:\n'
                '{admin_url}'
            ),
        },
    },

    # --- Bookings -----------------------------------------------------------
    'booking_request': {
        'en': {
            'subject': 'New booking request for your telescope',
            'body': (
                'Hello {owner},\n\n'
                '{requester} would like to book your telescope.\n\n'
                'Telescope: {telescope}\n'
                'Requested times (UTC):\n'
                '{windows}\n\n'
                'Approve or decline the request here:\n'
                '{review_url}'
            ),
        },
        'es': {
            'subject': 'Nueva solicitud de reserva para tu telescopio',
            'body': (
                'Hola, {owner}:\n\n'
                '{requester} quiere reservar tu telescopio.\n\n'
                'Telescopio: {telescope}\n'
                'Horarios solicitados (UTC):\n'
                '{windows}\n\n'
                'Aprueba o rechaza la solicitud aquí:\n'
                '{review_url}'
            ),
        },
    },
    'booking_reserved': {
        'en': {
            'subject': 'Your Seleno booking is confirmed',
            'body': (
                'Hello {username},\n\n'
                'Good news: your booking #{booking_id} has been approved.\n\n'
                'Telescope: {telescope}\n'
                'Time (UTC): {window}\n\n'
                'See your bookings here:\n{details_url}'
            ),
        },
        'es': {
            'subject': 'Tu reserva de Seleno está confirmada',
            'body': (
                'Hola, {username}:\n\n'
                'Buenas noticias: tu reserva n.º {booking_id} ha sido aprobada.\n\n'
                'Telescopio: {telescope}\n'
                'Horario (UTC): {window}\n\n'
                'Consulta tus reservas aquí:\n{details_url}'
            ),
        },
    },
    'booking_rejected': {
        'en': {
            'subject': 'Your Seleno booking request was declined',
            'body': (
                'Hello {username},\n\n'
                "Unfortunately, the owner couldn't accept your booking #{booking_id}.\n\n"
                'Telescope: {telescope}\n'
                'Time (UTC): {window}\n\n'
                'You can request another time or choose a different telescope here:\n'
                '{details_url}'
            ),
        },
        'es': {
            'subject': 'Tu solicitud de reserva de Seleno ha sido rechazada',
            'body': (
                'Hola, {username}:\n\n'
                'Lamentablemente, el propietario no ha podido aceptar tu reserva '
                'n.º {booking_id}.\n\n'
                'Telescopio: {telescope}\n'
                'Horario (UTC): {window}\n\n'
                'Puedes solicitar otro horario o elegir otro telescopio aquí:\n'
                '{details_url}'
            ),
        },
    },
    'booking_cancelled': {
        'en': {
            'subject': 'Your Seleno booking was cancelled',
            'body': (
                'Hello {username},\n\n'
                'The telescope owner has cancelled your booking #{booking_id}.\n\n'
                'Telescope: {telescope}\n'
                'Time (UTC): {window}\n\n'
                'You can request another time or choose a different telescope here:\n'
                '{details_url}'
            ),
        },
        'es': {
            'subject': 'Tu reserva de Seleno ha sido cancelada',
            'body': (
                'Hola, {username}:\n\n'
                'El propietario del telescopio ha cancelado tu reserva n.º {booking_id}.\n\n'
                'Telescopio: {telescope}\n'
                'Horario (UTC): {window}\n\n'
                'Puedes solicitar otro horario o elegir otro telescopio aquí:\n'
                '{details_url}'
            ),
        },
    },
    'booking_updated': {
        'en': {
            'subject': 'Your Seleno booking was updated',
            'body': (
                'Hello {username},\n\n'
                'The status of your booking #{booking_id} has changed.\n\n'
                'Telescope: {telescope}\n'
                'Time (UTC): {window}\n\n'
                'See the details here:\n{details_url}'
            ),
        },
        'es': {
            'subject': 'Tu reserva de Seleno se ha actualizado',
            'body': (
                'Hola, {username}:\n\n'
                'El estado de tu reserva n.º {booking_id} ha cambiado.\n\n'
                'Telescopio: {telescope}\n'
                'Horario (UTC): {window}\n\n'
                'Consulta los detalles aquí:\n{details_url}'
            ),
        },
    },

    # --- Store --------------------------------------------------------------
    'order_confirmation': {
        'en': {
            'subject': '{test}Your Seleno order {order_number}',
            'body': (
                '{test_notice}'
                'Hello {name},\n\n'
                'Thank you for your order. Your payment has been received and we are '
                'getting it ready.\n\n'
                'Order {order_number}\n'
                '{summary}\n\n'
                'Delivering to:\n'
                '{address}\n\n'
                '{link_block}'
                "We'll email you again as soon as it's on its way. If anything looks "
                'wrong, just reply to this email.'
            ),
            'link_block': 'Track your order here:\n{link}\n\n',
        },
        'es': {
            'subject': '{test}Tu pedido de Seleno {order_number}',
            'body': (
                '{test_notice}'
                'Hola, {name}:\n\n'
                'Gracias por tu pedido. Hemos recibido el pago y ya lo estamos '
                'preparando.\n\n'
                'Pedido {order_number}\n'
                '{summary}\n\n'
                'Dirección de entrega:\n'
                '{address}\n\n'
                '{link_block}'
                'Te escribiremos de nuevo en cuanto esté en camino. Si algo no es '
                'correcto, solo tienes que responder a este correo.'
            ),
            'link_block': 'Sigue tu pedido aquí:\n{link}\n\n',
        },
    },
    'order_shipped': {
        'en': {
            'subject': '{test}Your Seleno order {order_number} has been sent',
            'body': (
                'Hello {name},\n\n'
                'Good news: your order {order_number} is on its way.\n'
                '{tracking_line}\n'
                '{summary}\n\n'
                'If you have any questions, just reply to this email.'
            ),
            'tracking_line': 'Tracking reference: {tracking}\n',
        },
        'es': {
            'subject': '{test}Tu pedido de Seleno {order_number} ha sido enviado',
            'body': (
                'Hola, {name}:\n\n'
                'Buenas noticias: tu pedido {order_number} ya está en camino.\n'
                '{tracking_line}\n'
                '{summary}\n\n'
                'Si tienes alguna pregunta, solo tienes que responder a este correo.'
            ),
            'tracking_line': 'Referencia de seguimiento: {tracking}\n',
        },
    },
    # Goes to the Seleno team, so English only
    'order_alert': {
        'en': {
            'subject': '{test}New store order {order_number}',
            'body': (
                'New paid order {order_number} ({total}).\n\n'
                '{summary}\n\n'
                'Send to:\n'
                '{address}\n\n'
                'Email: {email}\n'
                '{phone_line}'
                '{note_line}'
                '{admin_block}'
            ),
        },
    },
}


# --- Helpers ----------------------------------------------------------------

def language_of(value):
    """The supported language for a code like 'es', 'es-ES' or an Accept-Language header."""
    if not isinstance(value, str):
        return DEFAULT_LANGUAGE
    code = value.split(',')[0].split(';')[0].strip().lower()[:2]
    return code if code in SIGN_OFF else DEFAULT_LANGUAGE


def _text(name, lang):
    entry = COPY[name]
    return entry.get(language_of(lang)) or entry[DEFAULT_LANGUAGE]


def _render(template, lang, /, *, signed=True, **values):
    text = _text(template, lang)
    # A header must stay on one line, whatever a form submitted
    subject = ' '.join(text['subject'].format(**values).split())
    body = text['body'].format(**values)
    if signed:
        body = f'{body}\n\n{SIGN_OFF[language_of(lang)]}'
    return Email(subject, body + '\n')


def _window(start, end):
    if start.date() == end.date():
        return f"{start:%Y-%m-%d %H:%M} – {end:%H:%M}"
    return f"{start:%Y-%m-%d %H:%M} – {end:%Y-%m-%d %H:%M}"


def _order_summary(order, lang):
    labels = ORDER_LABELS[language_of(lang)]
    money = lambda pence: format_pence(pence, order.currency)
    lines = [f'  {item.quantity} x {item.product_name}  {money(item.line_pence)}' for item in order.items]
    lines.append(f"  {labels['delivery']} ({order.shipping_label})  {money(order.shipping_pence)}")
    lines.append(f"  {labels['total']}  {money(order.total_pence)}")
    return '\n'.join(lines)


def _address(order):
    return '\n'.join(f'  {line}' for line in order.address_lines)


# --- The emails -------------------------------------------------------------

def two_factor_code(lang, username, code, minutes):
    return _render('two_factor_code', lang, username=username, code=code, minutes=minutes)


def password_reset(lang, username, url, minutes):
    return _render('password_reset', lang, username=username, url=url, minutes=minutes)


def password_changed(lang, username, contact_url):
    return _render('password_changed', lang, username=username, contact_url=contact_url)


def _ticket_next_step(name, lang, ticket_url):
    text = _text(name, lang)
    if ticket_url:
        return text['next_step_account'].format(ticket_url=ticket_url)
    return text['next_step_guest']


def ticket_received(lang, ticket_id, ticket_url=None):
    """ticket_url is for signed-in customers; guests have no ticket page."""
    return _render('ticket_received', lang, ticket_id=ticket_id,
                   next_step=_ticket_next_step('ticket_received', lang, ticket_url))


def ticket_reply_subject(lang, ticket_id):
    """The subject the admin reply form starts with."""
    return _text('ticket_reply', lang)['subject'].format(ticket_id=ticket_id)


def ticket_reply(lang, ticket_id, reply, subject=None, ticket_url=None):
    message = _render('ticket_reply', lang, ticket_id=ticket_id, reply=reply,
                      next_step=_ticket_next_step('ticket_reply', lang, ticket_url))
    return Email(' '.join((subject or message.subject).split()), message.body)


def ticket_alert(ticket_id, email, message_type, title, message, admin_url, attachment=None):
    return _render(
        'ticket_alert', DEFAULT_LANGUAGE, signed=False,
        ticket_id=ticket_id, email=email, message_type=message_type, title=title,
        message=message, admin_url=admin_url,
        attachment_line=f'Attachment: {attachment}\n' if attachment else '',
    )


def ticket_customer_reply(ticket_id, email, title, message, admin_url, attachment=None):
    return _render(
        'ticket_customer_reply', DEFAULT_LANGUAGE, signed=False,
        ticket_id=ticket_id, email=email, title=title, message=message, admin_url=admin_url,
        attachment_line=f'Attachment: {attachment}\n' if attachment else '',
    )


def booking_request(lang, owner, requester, telescope, windows, review_url):
    lines = '\n'.join(f'  {_window(start, end)}' for start, end in windows)
    return _render('booking_request', lang, owner=owner, requester=requester,
                   telescope=telescope, windows=lines, review_url=review_url)


def booking_decision(lang, status, username, booking_id, telescope, start, end, details_url):
    name = f'booking_{status}'
    if name not in ('booking_reserved', 'booking_rejected', 'booking_cancelled'):
        name = 'booking_updated'
    return _render(name, lang, username=username, booking_id=booking_id, telescope=telescope,
                   window=_window(start, end), details_url=details_url)


def order_confirmation(order, link=None):
    lang = order.language
    text = _text('order_confirmation', lang)
    notice = f'{TEST_ORDER_NOTICE[language_of(lang)]}\n\n' if order.is_test_mode else ''
    return _render(
        'order_confirmation', lang,
        test='[TEST] ' if order.is_test_mode else '', test_notice=notice,
        name=order.full_name, order_number=order.order_number,
        summary=_order_summary(order, lang), address=_address(order),
        link_block=text['link_block'].format(link=link) if link else '',
    )


def order_shipped(order):
    lang = order.language
    text = _text('order_shipped', lang)
    tracking = order.tracking_reference
    return _render(
        'order_shipped', lang,
        test='[TEST] ' if order.is_test_mode else '',
        name=order.full_name, order_number=order.order_number,
        summary=_order_summary(order, lang),
        tracking_line=text['tracking_line'].format(tracking=tracking) if tracking else '',
    )


def order_alert(order, admin_url=None):
    return _render(
        'order_alert', DEFAULT_LANGUAGE, signed=False,
        test='[TEST] ' if order.is_test_mode else '',
        order_number=order.order_number,
        total=format_pence(order.total_pence, order.currency),
        summary=_order_summary(order, DEFAULT_LANGUAGE), address=_address(order),
        email=order.email,
        phone_line=f'Phone: {order.phone}\n' if order.phone else '',
        note_line=f'Note: {order.customer_note}\n' if order.customer_note else '',
        admin_block=f'\n{admin_url}' if admin_url else '',
    )
