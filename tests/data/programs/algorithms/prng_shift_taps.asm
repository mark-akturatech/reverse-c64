// KB snippet random-numbers/16-bit-shift-register-pseudo-random-step, converted to
// KickAssembler (`.label` for `sr=$FD`, a routine label). Harness: the seed and a call.
.label sr = $fd
BasicUpstart2(start)
start:  lda #$01
        sta sr
        lda #$80
        sta sr+1
        jsr step
        sta $0400
        rts
step:
lda sr+1
asl
asl
eor sr+1
asl
eor sr+1
asl
asl
eor sr+1
asl
rol sr
rol sr+1
rts
