"""Compile actual guide models/navigation and run JVM fixtures using cached tools."""
from pathlib import Path
import os
import shutil
import subprocess

root = Path(__file__).resolve().parents[2]
if not os.environ.get('ANDROID_HOME'):
    raise SystemExit('Set ANDROID_HOME to the Android SDK directory with platform 34 installed.')
android = Path(os.environ['ANDROID_HOME'])/'platforms/android-34/android.jar'
if not android.is_file():
    raise SystemExit('Install Android SDK platform 34 under ANDROID_HOME.')
cache = Path(os.environ.get('GRADLE_USER_HOME', root/'tools/test/.work/gradle'))/'caches/modules-2/files-2.1'
jars = list((cache/'org.jetbrains.kotlin').rglob('*.jar')) + list((cache/'org.jetbrains.intellij.deps').rglob('*.jar')) + list((cache/'org.jetbrains/annotations').rglob('*.jar'))
stdlib = next(p for p in jars if p.name == 'kotlin-stdlib-1.9.24.jar')
compiler = os.pathsep.join(map(str, jars))
work = root/'tools/test/.work/guide-paging'
work.mkdir(parents=True,exist_ok=True)
out = work/'guide-tests.jar'
app = root/'android/app/src/main/java/com/netscooby/rooftoptv'
sources = [app/'Api.kt', app/'PlaybackMode.kt', app/'ThirdPartyNotice.kt', app/'SourcePreferences.kt',
           app/'MultiviewLayout.kt', root/'tools/test/android-guide/MultiviewLayoutTest.kt',
           *[app/'guide'/name for name in ('GuideSchedule.kt', 'GuideFilterPreferences.kt', 'GuideNavigation.kt', 'GuideFixtures.kt')],
           root/'tools/test/android-guide/GuideTest.kt', root/'tools/test/android-guide/SourcePreferencesTest.kt']
java = shutil.which('java')
subprocess.run([java, '-cp', compiler, 'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect',
                '-classpath', str(android) + os.pathsep + compiler, '-d', str(out), *map(str, sources)], check=True)
subprocess.run([java, '-cp', os.pathsep.join(map(str, (out, stdlib, android))),
                'com.netscooby.rooftoptv.guide.GuideTestKt', str(root/'android/app/src/main/assets/third-party-notices.txt')], check=True)
