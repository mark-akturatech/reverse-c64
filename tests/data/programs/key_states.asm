// The key the KERNAL found last, told apart in one routine and waited for in another, while a
// store with an index that could reach the cell runs elsewhere (index-sets).
BasicUpstart2(start)

.const key = $c5

start:
main:
    jsr clear_there
    jsr check_keys
    jmp main

clear_there:
    lda $dc01
    and #$7f
    tax
    lda #0
    sta $60,x
    rts

check_keys:
    lda key
    cmp #64                 // no key
    bne !+
    rts
!:  cmp #3
    bne !+
    inc $d020
    jmp wait_release
!:  cmp #6
    bne !+
    inc $d021
    jmp wait_release
!:  cmp #5
    beq !+
    rts
!:  dec $d020
    // fall through
wait_release:
    lda key
wait_compare:
    cmp #64
    bne wait_release
    rts
