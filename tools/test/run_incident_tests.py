"""Compile/run actual pure Kotlin incident detector and unchanged recovery policy using cached build tools."""
from pathlib import Path
import os, shutil, subprocess
root = Path(__file__).resolve().parents[2]
cache = Path(os.environ.get('GRADLE_USER_HOME', root/'tools/test/.work/gradle')) / 'caches/modules-2/files-2.1'
jars = list((cache / 'org.jetbrains.kotlin').rglob('*.jar')) + list((cache / 'org.jetbrains.intellij.deps').rglob('*.jar')) + list((cache / 'org.jetbrains/annotations').rglob('*.jar'))
stdlib = next(p for p in jars if p.name == 'kotlin-stdlib-1.9.24.jar')
cp = os.pathsep.join(map(str, jars))
java = shutil.which('java')
assert java and jars
work = root / 'tools/test/.work/incident-jvm'
work.mkdir(parents=True,exist_ok=True)
for source, test, main in [('PlaybackIncident.kt', 'android-playback/IncidentTest.kt', 'IncidentTestKt'),
                           ('StreamRecovery.kt', 'recovery_policy_test.kt', 'Recovery_policy_testKt'),
                           ('RecoveryPosition.kt','android-playback/RecoveryPositionTest.kt','RecoveryPositionTestKt')]:
    out = work / (main + '.jar')
    subprocess.run([java, '-cp', cp, 'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler', '-no-stdlib', '-no-reflect',
                    '-classpath', cp, '-d', str(out), str(root / 'android/app/src/main/java/com/netscooby/rooftoptv' / source),
                    str(root / 'tools/test' / test)], check=True)
    subprocess.run([java, '-cp', str(out) + os.pathsep + str(stdlib), 'com.netscooby.rooftoptv.' + main], check=True)

clock_out = work / 'playback-clock.jar'
subprocess.run([java,'-cp',cp,'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect',
    '-classpath',cp,'-d',str(clock_out),
    str(root/'android/app/src/main/java/com/netscooby/rooftoptv/PlaybackClock.kt'),
    str(root/'android/app/src/main/java/com/netscooby/rooftoptv/LiveSeek.kt'),
    str(root/'tools/test/android-playback/LiveSeekTest.kt'),
    *[str(root/'tools/test/android-playback'/f) for f in ('Clock.kt','ClockPlayer.kt','PlaybackClockTest.kt')]],check=True)
subprocess.run([java,'-cp',str(clock_out)+os.pathsep+str(stdlib),'com.netscooby.rooftoptv.PlaybackClockTestKt'],check=True)
subprocess.run([java,'-cp',str(clock_out)+os.pathsep+str(stdlib),'com.netscooby.rooftoptv.LiveSeekTestKt'],check=True)

coroutines = next((cache/'org.jetbrains.kotlinx/kotlinx-coroutines-core-jvm/1.8.1').rglob('*.jar'))
fixtures = root / 'tools/test/android-playback'
out = work / 'owners.jar'
sources = [fixtures / f for f in ('Clock.kt','ComposeState.kt','Media.kt','ExoPlayer.kt','MultiviewTest.kt','IncidentStub.kt','Uri.kt','Hls.kt','Http.kt','QualityTest.kt','CodecContext.kt','CodecPlatform.kt','CodecFormat.kt','CodecLog.kt','CodecAdapter.kt','CodecRenderers.kt','CodecHintsTest.kt')]
sources += [root/'android/app/src/main/java/com/netscooby/rooftoptv'/f for f in ('LivePlayback.kt','StreamRecovery.kt','RecoveryPosition.kt','PlaybackQuality.kt','PlaybackMode.kt','PlaybackRenderers.kt','RecentChannels.kt')]
sources += [fixtures/'RecentChannelsTest.kt']
sources += [fixtures/name for name in ('Analytics.kt', 'OptIn.kt', 'UnstableApi.kt')]
subprocess.run([java,'-cp',cp,'org.jetbrains.kotlin.cli.jvm.K2JVMCompiler','-no-stdlib','-no-reflect',
    '-classpath',str(coroutines)+os.pathsep+cp,'-d',str(out),*map(str,sources)],check=True)
subprocess.run([java,'-cp',os.pathsep.join(map(str,(out,stdlib,coroutines))),'com.netscooby.rooftoptv.MultiviewTestKt'],check=True)

subprocess.run([java,'-cp',os.pathsep.join(map(str,(out,stdlib,coroutines))),'com.netscooby.rooftoptv.QualityTestKt'],check=True)
subprocess.run([java,'-cp',os.pathsep.join(map(str,(out,stdlib,coroutines))),'com.netscooby.rooftoptv.RecentChannelsTestKt'],check=True)

subprocess.run([java,'-cp',os.pathsep.join(map(str,(out,stdlib,coroutines))),'com.netscooby.rooftoptv.CodecHintsTestKt'],check=True)
