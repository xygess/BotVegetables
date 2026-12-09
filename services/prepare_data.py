def prepare_json(ord):
    while len(ord) >= 500:
        key_to_remove = list(ord.keys())[0]
        ord.pop(key_to_remove)
    return ord


def order_text(cart):
    return "\n".join([f"{key} - {value} кг" for key, value in cart.items()])
