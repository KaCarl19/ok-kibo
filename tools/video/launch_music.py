"""100 BPM 原创发布预告。D 小调五度动机，后半段移到降 B 大和弦。"""
import numpy as np

from tools.video.launch_edit import CARDS, CUTS, SLAM
from tools.video.synth import Event, RATE, TAU, filtered, percussion, tonal


def compose():
    rng=np.random.default_rng(8204)
    mix=np.zeros((60*RATE,2),np.float32)
    beat=.60

    def place(at, sound, gain, pan=0):
        start=round(at*RATE)
        n=min(len(sound),len(mix)-start)
        voice=sound[:n]
        if voice.ndim==1:
            voice=voice[:,None]
        mix[start:start+n]+=gain*voice*np.sqrt([1-pan,1+pan])

    def timebase(seconds):
        return np.arange(round(seconds*RATE))/RATE

    def note(at,midi,duration,gain,patch):
        event=Event(at/beat,duration/beat,440*2**((midi-69)/12),.77)
        sound=tonal(patch,event,duration,RATE,rng)
        place(at,sound,gain)
        if patch=="epiano":
            for delay,level,pan in ((.24,.24,-.65),(.54,.15,.65),(.94,.07,-.32)):
                place(at+delay,sound,gain*level,pan)

    def boom(at,gain):
        t=timebase(1.65)
        place(at,np.sin(TAU*(42*t+1.8*(-np.expm1(-t/.14))))*np.exp(-3*t)*np.minimum(1,t/.009),gain)

    def horn(at,midi,dur,gain):
        t=timebase(dur)
        hz=440*2**((midi-69)/12)
        env=np.minimum(t/.075,1)*np.exp(-1.85*t/dur)*np.minimum((dur-t)/(.24*dur),1)
        # Additive saw pair with a closing harmonic cutoff and a slight pitch scoop.
        for cents,pan in ((-9,-.65),(7,.65)):
            phase=TAU*hz*2**(cents/1200)*(t+.0018*np.exp(-13*t))
            brass=sum(np.sin(k*phase)*np.exp(-k*(.04+.22*t/dur))/k for k in range(1,25))
            place(at,brass*env,gain*.56,pan)

    def skin(at,pitch,gain,pan=0):
        t=timebase(.84)
        phase=TAU*(pitch*t+1.65*(-np.expm1(-t/.052)))
        wave=(np.sin(phase)*np.exp(-6*t)+.42*np.sin(1.57*phase)*np.exp(-9*t)
              +.18*np.sin(2.43*phase)*np.exp(-14*t))
        wave+=.26*filtered(rng.normal(size=len(t)),4800,RATE)*np.exp(-57*t)
        wave*=np.minimum(t/.002,1)
        place(at,wave,gain,pan)
        place(at+.095,wave,gain*.17,-pan)

    def drum(at,kind,gain,pan=0):
        place(at,percussion(kind,.35,RATE,rng),gain,pan)

    def metal(at,gain,dur=1.3):
        t=timebase(dur)
        bell=sum(np.sin(TAU*f*t)*np.exp(-(2.8+i)*t) / (1+i*.42)
                 for i,f in enumerate((418,723,1167,1901,2831,4307)))
        place(at,bell*np.minimum(1,t/.0018)*np.minimum(1,(dur-t)/.08),gain,.32)

    def rise(at,dur,gain):
        t=timebase(dur)
        u=t/dur
        noise=percussion("riser",dur,RATE,rng)[:len(t),0]
        sweep=np.sin(TAU*(90*t+dur*105*u**3))*.11*u**2
        place(at,(noise+sweep)*np.minimum((dur-t)/.012,1),gain)

    def pulse(at,gain):
        t=timebase(.42)
        place(at,np.sin(TAU*(48*t+.4*(-np.expm1(-t/.05))))*np.exp(-12*t)*np.minimum(t/.008,1),gain)

    def spiccato(at,midi,gain):
        t=timebase(.24)
        phase=TAU*440*2**((midi-69)/12)*t
        env=np.minimum(1,t/.022)*np.exp(-17*t)*np.minimum((.24-t)/.04,1)
        for ratio,pan in ((.997,-.58),(1.004,.58)):
            s=sum(np.sin(k*phase*ratio+.21*k)*np.exp(-k*t)/k for k in range(1,12))
            place(at,s*env,.47*gain,pan)

    # The three isolated piano attacks match the three opening cuts.
    for t,midi in ((0,50),(3.15,57),(6.30,53)):
        note(t,midi,1.45,.37,"epiano")
    note(0,38,8.6,.24,"pad")
    note(.5,45,8.2,.12,"pad")
    for j in range(16):
        pulse(j*beat,.13 if j%2 else .21)
        drum(j*beat+.28,"woodblock",.045+.003*j,(-1)**j*.35)
    rise(8.3,1.69,.97)
    horn(10,38,2.15,.72)
    boom(10,.75)
    for j in range(40):
        s=10+j*.30
        spiccato(s,(38,45,38,41,38,48,45,41)[j%8],.17+.006*j)
        if j%4==0:
            skin(s,79,.21+j*.007,-.26)
    for at in CARDS:
        boom(at,.53)
        metal(at,.16)
        skin(at,66,.52)
    rise(19.7,2.28,1.05)
    # Cut the room tails as well, then inhale into the downbeat.
    mix[round(21.88*RATE):22*RATE]*=np.linspace(1,0,22*RATE-round(21.88*RATE))[:,None]
    mix[22*RATE:24*RATE]=0
    rise(22.88,1.12,.98)

    for bar in range(9):
        at=24+2.4*bar
        root=(38,34,41,36,34,41,36,38,38)[bar]
        chord=(0,3,7) if root==38 else (0,4,7)
        length=min(2.12,43.82-at)
        for step in chord:
            note(at,root+12+step,length,.34 if bar<4 else .43,"pad")
        for j in range(8):
            s=at+j*.30
            if s>=43.92:
                break
            spiccato(s,root+(0,12,7,12,0,7,12,7)[j],.43)
            note(s,root-12+(12 if j in (3,7) else 0),.205,.72 if j%2==0 else .48,"bass")
            drum(s,"hat",.26,(-1)**j*.44)
            if j in (0,3,4,6):
                skin(s,(64,93,76,106)[(0,3,4,6).index(j)],.75 if j==0 else .49,(-1)**j*.34)
            if j in (2,6):
                drum(s,"snare",.95)
                drum(s+.019,"clap",.94,.40)
            if bar>=4 and j in (0,3,6):
                note(s,root+24+(7 if j==3 else 0),.43,.31,"lead")
    for at in CUTS:
        boom(at,.72 if at in (24,33.6,38.4) else .39)
        metal(at,.19 if at in (24,33.6,38.4) else .085)
    for at,key in ((24,38),(28.8,41),(33.6,46),(38.4,36),(42,38)):
        horn(at,key,1.35,.46)
    rise(32.72,.87,1.05)
    cut=round(43.78*RATE)
    mix[cut:44*RATE]*=np.linspace(1,0,44*RATE-cut)[:,None]
    mix[44*RATE:]=0
    note(44,38,5.4,.22,"pad")
    note(44.5,57,4.7,.10,"pad")
    for j in range(5):
        pulse(44.5+j*1.2,.21)
    for j in range(10):
        spiccato(50+j*.3,(38,45,50,53,57)[j%5],.20+j*.055)
        skin(50+j*.3,71+j*4,.20+.026*j,(-1)**j*.40)
    rise(50.55,2.44,1.12)
    boom(SLAM,1.0)
    horn(SLAM,38,5.65,.79)
    horn(SLAM+.018,45,4.9,.39)
    skin(SLAM,62,.88)
    metal(SLAM,.33,3.4)
    for j,key in enumerate((50,57,62,65)):
        note(SLAM+j*.09,key,4.1,.38,"pad")
    note(55.4,69,2.3,.30,"epiano")
    mix[-RATE:]*=np.linspace(1,0,RATE)[:,None]**2
    # Shared soft saturation preserves inter-section dynamics before final R128 gain.
    return (.88*np.tanh(mix*1.24)).astype(np.float32)
