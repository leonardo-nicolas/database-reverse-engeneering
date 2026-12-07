"""Static checks only. Does not compile or install an MSI."""
from pathlib import Path
import re
import struct
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
NS = {'w': 'http://wixtoolset.org/schemas/v4/wxs'}
ASSETS = ROOT / 'installer-assets' / 'branding'


def load(name: str, license_enabled: bool) -> ET.Element:
    text = (ROOT / 'installer' / name).read_text(encoding='utf-8')
    text = re.sub(r'<\?if \$\(var\.HasLicense\) = 1 \?>(.*?)<\?endif\?>',
                  lambda match: match[1] if license_enabled else '', text, flags=re.S)
    assert '<?if' not in text and '<?endif' not in text
    return ET.fromstring(text)


def verify(license_enabled: bool) -> None:
    package = load('Package.wxs', license_enabled)
    ui = load('ScopeUI.wxs', license_enabled)
    product = package.find('w:Package', NS)
    assert product is not None
    assert product.get('Scope') == 'perUserOrMachine'
    assert product.get('UpgradeCode') == '{759E383E-3588-47C2-B82C-0B03D9B27D43}'
    assert product.get('ProductCode') == '$(var.ReleaseProductCode)'
    assert product.find('w:MediaTemplate', NS).get('EmbedCab') == 'yes'
    component_ids = {e.get('Id'): e for e in package.findall('.//w:Component', NS)}
    assert component_ids['StartMenuShortcut'].get('Guid') == '{9A19D969-5E4C-47A6-BBD9-776AF607B832}'
    assert component_ids['DesktopShortcut'].get('Guid') == '{1A70FB55-57EF-4F15-A388-8BBC7AE8D6D3}'
    for user, machine in (
        ('StartMenuShortcut', 'DBREMachineStartMenuShortcut'),
        ('DesktopShortcut', 'DBREMachineDesktopShortcut'),
        ('DBREUninstallShortcut', 'DBREMachineUninstallShortcut'),
    ):
        individual, global_scope = component_ids[user], component_ids[machine]
        assert individual.get('Condition') == 'NOT ALLUSERS'
        assert global_scope.get('Condition') == 'ALLUSERS = 1'
        keys = [item.find('w:RegistryValue', NS) for item in (individual, global_scope)]
        assert keys[0].get('Name') != keys[1].get('Name')
        assert all(key.get('Root') == 'HKCU' and key.get('KeyPath') == 'yes' for key in keys)
        destinations = [item.find('w:Shortcut', NS).get('Target') for item in (individual, global_scope)]
        assert destinations[0] == destinations[1]
    directory_actions = {e.get('Action'): e for e in package.findall('.//w:SetProperty', NS)}
    for name in ('DBRE_SetUserFolder', 'DBRE_SetMachineFolder', 'DBRE_SetMachineMenu', 'DBRE_SetMachineDesktop'):
        assert directory_actions[name].get('Before') == 'CostInitialize'
        assert directory_actions[name].get('Sequence') == 'both'
    assert directory_actions['DBRE_SetUserFolder'].get('Value').startswith('[LocalAppDataFolder]Programs')
    assert directory_actions['DBRE_SetMachineFolder'].get('Value').startswith('[DBRE_MACHINE_PF]')
    assert 'NOT Installed' in directory_actions['DBRE_SetMachineFolder'].get('Condition')
    assert not package.findall('.//w:RemoveFile', NS)
    assert not package.findall('.//w:RemoveFolder', NS)
    assert not package.findall('.//w:InstallExecuteSequence', NS)
    custom_actions = {a.get('Id'): a for a in package.findall('.//w:CustomAction', NS)}
    assert set(custom_actions) == {'DBRELaunchApp'}
    assert all(a.get('DllEntry') == 'WixUnelevatedShellExec' and a.get('Execute') == 'immediate' for a in custom_actions.values())
    dialogs = {d.get('Id'): d for d in ui.findall('.//w:Dialog', NS)}
    external = {d.get('Id') for d in ui.findall('.//w:DialogRef', NS)}
    # Stock dialogs in WiX 7.0.1 have non-virtual Dialog IDs even though
    # their sequence symbols are virtual. Never define or reference either.
    native_reserved = {'ProgressDlg', 'ExitDialog'}
    assert all(name.startswith('DBRE') for name in dialogs)
    assert not native_reserved.intersection(dialogs.keys() | external)
    for element in ui.iter():
        assert element.get('Dialog') not in native_reserved
        if element.tag.endswith('Publish') and element.get('Event') in ('SpawnDialog', 'NewDialog'):
            assert element.get('Value') not in native_reserved
    binaries = {b.get('Id') for b in package.findall('.//w:Binary', NS)}
    for name, dialog in dialogs.items():
        controls = dialog.findall('w:Control', NS)
        assert len({c.get('Id') for c in controls}) == len(controls), name
        width, height = int(dialog.get('Width')), int(dialog.get('Height'))
        for control in controls:
            x, y, w, h = (int(control.get(a)) for a in ('X', 'Y', 'Width', 'Height'))
            assert 0 <= x <= x+w <= width and 0 <= y <= y+h <= height, (name, control.get('Id'))
            if control.get('Type') in ('Bitmap', 'Icon'):
                assert control.get('Text') in binaries
            for pub in control.findall('w:Publish', NS):
                if pub.get('Event') in ('SpawnDialog', 'NewDialog'):
                    assert pub.get('Value') in dialogs or pub.get('Value') in external
                if pub.get('Event') == 'DoAction':
                    assert name == 'DBREExitDialog' and control.get('Id') == 'Finish'
                    assert pub.get('Value') in custom_actions
                    assert 'NOT Installed' in pub.get('Condition') and 'REMOVE' in pub.get('Condition')
    seq = {e.get('Dialog'): e for e in ui.findall('.//w:InstallUISequence/w:Show', NS)}
    assert seq['DBREScopeDlg'].get('Before') == 'FindRelatedProducts'
    assert seq['DBREConfirmDlg'].get('Sequence') == '1230'
    assert seq['DBRERemoveDlg'].get('Sequence') == '1260'
    assert 'UILevel = 5' in seq['DBRERemoveDlg'].get('Condition')
    assert 'UPGRADINGPRODUCTCODE' in seq['DBRERemoveDlg'].get('Condition')
    assert seq['DBREProgressDlg'].get('Before') == 'ExecuteAction'
    assert seq['DBREExitDialog'].get('OnExit') == 'success'
    assert ui.find('.//w:AdminUISequence/w:Show[@Dialog="DBREAdminExitDialog"]', NS).get('OnExit') == 'success'
    assert [e.get('Dialog') for e in ui.findall('.//w:InstallUISequence/w:Show', NS) if e.get('OnExit') == 'success'] == ['DBREExitDialog']
    assert [e.get('Dialog') for e in ui.findall('.//w:InstallUISequence/w:Show', NS) if e.get('Before') == 'ExecuteAction'] == ['DBREProgressDlg']
    assert ('DBRELicenseDlg' in dialogs) == license_enabled
    assert ('DBRELicenseDlg' in seq) == license_enabled
    accept_conditions = [e for e in package.findall('.//w:Launch', NS) if 'DBRE_ACCEPT_LICENSE' in e.get('Condition', '')]
    assert bool(accept_conditions) == license_enabled
    if license_enabled:
        assert seq['DBRELicenseDlg'].get('Before') == 'LaunchConditions'
        assert package.find('.//w:Property[@Id="DBRE_ACCEPT_LICENSE"]', NS).get('Secure') == 'yes'
    assert dialogs['DBRERemoveDlg'].find('w:Control[@Id="Cancel"]', NS).get('Default') == 'yes'
    exit_dialog = dialogs['DBREExitDialog']
    assert exit_dialog.find('w:Control[@Id="LaunchApp"]', NS).get('Type') == 'CheckBox'
    open_notes = exit_dialog.find('w:Control[@Id="OpenNotes"]', NS)
    assert open_notes.get('Type') == 'PushButton'
    assert open_notes.find('w:Publish[@Event="SpawnDialog"]', NS).get('Value') == 'DBREReleaseNotesDlg'
    notes = dialogs['DBREReleaseNotesDlg'].find('w:Control[@Type="ScrollableText"]/w:Text', NS)
    assert notes.get('SourceFile') == '$(var.NotesRtf)'
    for event in ('SetProgress', 'ActionText'):
        assert dialogs['DBREProgressDlg'].find(f'.//w:Subscribe[@Event="{event}"]', NS) is not None
    print(f'PASS: estrutura de pacote e UI, licença={license_enabled}; {len(dialogs)} diálogos próprios')


def verify_assets() -> None:
    for name, expected in [('banner', (493, 58)), ('banner-remove', (493, 58)), ('dialog', (493, 312)), ('dialog-remove', (493, 312))]:
        data = (ASSETS / f'{name}.bmp').read_bytes()
        assert data[:2] == b'BM'
        assert struct.unpack_from('<ii', data, 18) == expected
        assert struct.unpack_from('<H', data, 28)[0] == 24
    for name in ('app.ico', 'app-remove.ico'):
        data = (ASSETS / name).read_bytes()
        reserved, kind, count = struct.unpack_from('<HHH', data, 0)
        assert reserved == 0 and kind == 1 and count >= 3
    script = (ROOT / 'gerar-instalador-msi.ps1').read_text(encoding='utf-8-sig')
    for term in ('-ext WixToolset.Util.wixext/7.0.1', '-d "HasLicense=$hasLicense"', '-d "NotesFile=$notesFile"', '-d "NotesRtf=$notesRtf"', '-d "BrandingDir=$branding"', '-d "LicenseRtf=$licenseRtf"', 'ConvertTo-InstallerRtf', 'Get-FileHash', 'Start-Transcript'):
        assert term in script, term
    assert '-sval' not in script and '-sice' not in script
    assert 'msi validate -intermediateFolder $cabAudit $artifact' in script
    assert "Join-Path $buildWork 'Payload.generated.wxs'" in script
    assert 'Move-Item -LiteralPath $artifact -Destination $published' in script
    assert 'wix-compiler-$id.log' in script and '2>&1 | ForEach-Object' in script
    assert '$buildCandidates' in script and "Join-Path $_.FullName 'database_reverse_engineering.exe'" in script
    ET.parse(ROOT / 'installer' / 'ScopeFix.pt-BR.wxl')
    print('PASS: recursos BMP/ICO, localização, parâmetros de build e validação padrão')


if __name__ == '__main__':
    verify(False)
    verify(True)
    verify_assets()
    print('Validação estática concluída; WiX, PowerShell e instalação Windows NÃO executados.')
