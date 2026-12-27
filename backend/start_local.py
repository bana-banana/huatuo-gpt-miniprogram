"""Interactive Windows entry point. The key never crosses the browser boundary."""
from dataclasses import replace
import getpass
import os
import sys
import warnings
import webbrowser
from hfa_gateway import config, credentials, server


def prompt(label):
    if not sys.stdin.isatty():
        raise RuntimeError('请在本机控制台内启动。')
    with warnings.catch_warnings():
        warnings.simplefilter('error', getpass.GetPassWarning)
        key = getpass.getpass(f'{label} API 密钥（输入不显示，留空仅预览界面）：').strip()
    if key and (not key.isascii() or not key.isprintable() or ' ' in key):
        raise RuntimeError('密钥格式无效，请重新启动。')
    return key


def model_for(choice):
    if choice in ('2', 'ds', 'deepseek', 'flash', config.DS_FLASH):
        return config.Model('deepseek', config.DS_FLASH)
    if choice in ('3', 'pro', config.DS_PRO):
        return config.Model('deepseek', config.DS_PRO)
    if choice in ('', '1', 'gpt', 'openai'):
        return config.Model('openai', config.GPT_DEFAULT)
    return None


def choose_start():
    while True:
        print('  1  OpenAI GPT（默认）')
        print('  2  DeepSeek Flash')
        print('  3  DeepSeek Pro')
        print('  4  更换或删除本机密钥')
        print('  0  仅预览（不读取密钥）')
        choice = input('选择 [1/2/3/4/0]，直接回车选 GPT：').strip().lower()
        if choice == '0':
            return config.Model('openai', config.GPT_DEFAULT), 'preview'
        if choice == '4':
            action = input('1 更换并启动  /  2 删除本机密钥  /  回车返回：').strip()
            if action == '1':
                model = model_for(input('更换并启动：1 OpenAI / 2 DeepSeek Flash / 3 DeepSeek Pro：').strip().lower() or '-')
                if model:
                    return model, 'replace'
            if action == '2':
                provider = {'1': 'openai', '2': 'deepseek'}.get(
                    input('删除哪家的本机密钥？1 OpenAI / 2 DeepSeek（Flash 和 Pro 共用）/ 回车取消：').strip())
                if provider:
                    try:
                        removed = credentials.remove(provider)
                        print('已删除本机密钥。已启动的窗口须单独关闭。' if removed else '没有找到该服务的本机密钥。')
                    except OSError:
                        print('未能删除，请检查 Windows 凭据管理器。')
            continue
        model = model_for(choice)
        if model:
            return model, 'auto'
        print('请输入菜单中的数字。')


def configure(selected, mode):
    saved = ''
    if mode == 'auto':
        try:
            saved = credentials.load(selected.provider)
        except OSError:
            print('无法读取 Windows 凭据，本次输入只在当前窗口使用。')
            mode = 'temporary'
    if saved:
        print(f'已使用本机保存的 {selected.label} 密钥。')
    key = '' if mode == 'preview' else saved or prompt(selected.label)
    config.MODEL = replace(selected, key=key)
    if not key:
        print('当前仅供预览，问诊不会发送。')
        return
    if selected.provider == 'openai':
        name = input(f'GPT 模型（回车使用 {selected.id}）：').strip()
        try:
            config.MODEL = replace(config.MODEL, id=name or selected.id)
        except ValueError as exc:
            raise RuntimeError(str(exc)) from None
    status = server.health(force=True)
    if not status['ready']:
        hint = ' 可在启动菜单选 4 更换密钥。' if saved else ' 本次输入未保存。'
        raise RuntimeError(status['message'] + hint)
    if not saved and mode != 'temporary':
        try:
            credentials.save(selected.provider, key)
            print(f'{selected.label} 密钥已保存，下次启动自动使用。')
        except OSError:
            print('Windows 未能保存密钥，本次仍可使用，下次启动需重新输入。')
    print('模型访问权限已核对。实际生成仍受账户额度和权限限制。')


def main():
    print('深港医助  |  本机私密问诊')
    print('首次验证成功后，密钥将加密保存在当前账户的 Windows 凭据管理器中。')
    print('OpenAI 与 DeepSeek 分开保存，Flash 和 Pro 共用 DeepSeek 密钥。')
    if server.API_TOKEN:
        raise RuntimeError('当前启动器仅供本机使用，不支持预设 HFA_API_TOKEN。')
    for variable in ('OPENAI_API_KEY', 'DEEPSEEK_API_KEY'):
        os.environ.pop(variable, None)
    selected, mode = choose_start()
    configure(selected, mode)
    print(f'本次服务：{config.MODEL.label}  |  {config.MODEL.id}')
    try:
        gateway = server.Gateway(('127.0.0.1', config.SERVER_PORT), server.Handler)
    except OSError:
        # A preview or an unrelated program may already be using the default port.
        gateway = server.Gateway(('127.0.0.1', 0), server.Handler)
    with gateway:
        url = f'http://127.0.0.1:{gateway.server_port}/'
        print(f'本机地址：{url}   请保留此窗口，按 Ctrl+C 退出。')
        webbrowser.open(url)
        gateway.serve_forever()


if __name__ == '__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
    except RuntimeError as error:
        print(error)
        sys.exit(1)
    except Exception:
        print('启动失败。请检查端口和 Python 环境。')
        sys.exit(1)
    finally:
        config.MODEL = replace(config.MODEL, key='')
