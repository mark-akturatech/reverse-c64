// trace: the machine BASIC READY leaves, as a program that prints through the KERNAL relies
// on it: output to the screen, input from the keyboard, the cursor's screen and colour line,
// the line link table, the keyboard settings and CIA 1's keyboard ports. Each check that
// fails ends in its own loop
BasicUpstart2(start)
start:  sei                 // (no interrupt: the test runs with no KERNAL image)
        lda $9a             // DFLTO: the screen
        cmp #3
        bne bad_dev
        lda $99             // DFLTN: the keyboard
        bne bad_dev
        lda $d1             // PNT: the cursor's line on the screen
        ora $d6
        bne bad_line
        lda $d2
        cmp #$04
        bne bad_line
        lda $f4             // USER: its colour line
        cmp #$d8
        bne bad_line
        lda $d9             // LDTB1: line 0 starts a logical line on page 4
        cmp #$84
        bne bad_line
        lda $0289           // XMAX: ten keys in the buffer
        cmp #10
        bne bad_keys
        lda $0290           // KEYLOG: the KERNAL's table select
        cmp #$eb
        bne bad_keys
        lda $dc02           // CIA 1 drives the keyboard columns
        cmp #$ff
        bne bad_keys
        lda $dc03           // and reads the rows
        bne bad_keys
good:   inc $0400
        jmp good
bad_dev:
        inc $d020
        jmp bad_dev
bad_line:
        inc $d021
        jmp bad_line
bad_keys:
        inc $0401
        jmp bad_keys
