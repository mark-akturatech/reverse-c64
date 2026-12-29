// vic_layout, snapshot: the NMI vector already points at `nmi` when the snapshot is taken, so
// the handler could run before `start` has set the VIC bank. Its $D018 store is then also
// seen in the bank the snapshot holds, but only as a weak layout (`inferred`): the charset it
// would show there is a guess, not a fact, and names no data
* = $0318
        .word nmi
* = $4000
start:  lda $dd00
        and #$fc
        ora #$02
        sta $dd00
main:   lda #$1c
        sta $d018
loop:   jmp loop
nmi:    pha
        lda #$1e
        sta $d018
        pla
        rti
* = $3800
glyphs: .fill $800, (i * 7) & $ff | 1
