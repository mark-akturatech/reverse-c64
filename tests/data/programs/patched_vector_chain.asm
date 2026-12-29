// patched_vector_chain: a raster chain that moves itself on by patching its own install. `h1`
// installs its successor from `inst: lda #<h2 / ldx #>h2 / sta $0314 / stx $0315`; `h2` patches
// both immediates to `h3` in one block, so `h1` installs `h3` from then on; `h3` reinstalls `h1`.
// The words the two patched bytes cross (`h2`'s low with `h3`'s high, and the reverse) are never
// installed. Also a JMP whose operand is stored from two immediates one block patches (`a1` to
// `b1`), and a negative case whose two immediates are patched in different routines (`c2`).
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #<h1
        sta $0314
        lda #>h1
        sta $0315
        lda #50
        sta $d012
        lda #$1b
        sta $d011
        lda #$01
        sta $d01a
        cli
        jsr disp
        jsr patchj
        jsr disp
        jsr neg                         // (before the patches: `c2` is never installed)
        jsr nlo
        jsr nhi
loop:   jmp loop

h1:     inc $d020
inst:   lda #<h2
        ldx #>h2
        sta $0314
        stx $0315
        asl $d019
        jmp $ea81

disp:   lda #<a1                        // the JMP's operand from two immediates
        sta jv+1
dh:     lda #>a1
        sta jv+2
jv:     jmp $0000

patchj: lda #<b1                        // one block patches both immediates of `disp`
        sta disp+1
        lda #>b1
        sta dh+1
        rts

neg:    lda #<c1                        // negative: patched in two routines
        sta jw+1
nh:     lda #>c1
        sta jw+2
jw:     jmp $0000

nlo:    lda #<c2
        sta neg+1
        rts

nhi:    lda #>c2
        sta nh+1
        rts

a1:     inc $d021
        rts

c1:     inc $d022
        rts

*= $0a47
h2:     lda #<h3                        // one block patches both immediates of `inst`
        sta inst+1
        lda #>h3
        sta inst+3
        asl $d019
        jmp $ea81

*= $0b63
h3:     lda #$02
        sta $d020
        lda #<h1                        // reinstall `h1`
        sta $0314
        lda #>h1
        sta $0315
        asl $d019
        jmp $ea81

b1:     dec $d021
        rts

*= $0c71
c2:     dec $d022
        rts
